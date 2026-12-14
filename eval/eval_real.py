"""比较真实发票图片抽取结果与人工或文心标注。

逐张保存 JSONL 供续跑，并输出一致率及供人工看图裁决的 CSV 分歧清单。
"""

import argparse
import csv
import json
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from typing import Any

from app.extraction.cache import ExtractionCache
from app.extraction.extract import PROMPTS, extract_invoice
from app.llm import create_client
from app.schemas import Invoice
from eval.rate_limit import RateLimitedClient


# ---------- 字段比较 ----------

FIELDS = tuple(Invoice.model_fields)
MONEY_FIELDS = {"pre_tax_amount", "tax_amount", "total_amount"}


def normalized_text(value: object) -> str:
    """名称与项目忽略全半角括号及空白差异。"""
    return re.sub(r"\s+", "", str(value).translate(str.maketrans("（）", "()")))


def compare_field(field: str, expected: object, actual: object) -> bool | None:
    """空标注不计分母；金额和税率按明确容差比较。"""
    if expected is None:
        return None
    if actual is None:
        return False
    if field in MONEY_FIELDS:
        return abs(Decimal(str(expected)) - Decimal(str(actual))) <= Decimal("0.01")
    if field == "tax_rate":
        return abs(Decimal(str(expected)) - Decimal(str(actual))) <= Decimal("0.001")
    if field == "invoice_no":
        return re.sub(r"\s+", "", str(expected)) == re.sub(r"\s+", "", str(actual))
    if field in ("seller", "buyer"):
        return normalized_text(expected) == normalized_text(actual)
    if field == "item":
        left, right = normalized_text(expected), normalized_text(actual)
        return left in right or right in left
    return str(expected) == str(actual)


def compare_invoice(label: dict, invoice: Invoice) -> dict[str, bool | None]:
    """只比较模型 Invoice 能输出的九个字段，不比较发票代码。"""
    values = invoice.model_dump(mode="json")
    return {field: compare_field(field, label.get(field), values[field]) for field in FIELDS}


# ---------- 逐张评测与汇总 ----------

def read_cases(path: Path | None) -> list[dict[str, Any]]:
    """同一图片保留最新结果；调用失败需重跑。"""
    if path is None or not path.exists():
        return []
    latest = {case["image"]: case for case in (json.loads(line) for line in path.read_text("utf-8").splitlines())}
    return [case for case in latest.values() if case.get("extraction_failure") != "call"]


def evaluate(
    labels: list[dict], root: Path, client: RateLimitedClient,
    prompt: str = "v3", cache: ExtractionCache | None = None,
    case_path: Path | None = None, prior_cases: list[dict] | None = None,
    clock=perf_counter, image_dir: Path | None = None,
) -> dict | None:
    """逐图抽取，额度耗尽时保留已完成记录。"""
    selected = {label["image"]: label for label in labels}
    cases = [case for case in (prior_cases or []) if case["image"] in selected]
    done = {case["image"] for case in cases}
    for index, label in enumerate(labels, 1):
        image = label["image"]
        if image in done:
            continue
        started = clock()
        # 命中缓存时不会调用限速器，先清掉上一张的等待时间。
        client.last_wait_seconds = 0.0
        image_path = image_dir / Path(image).name if image_dir else root / image
        result = extract_invoice(image_path, client, prompt, cache)
        if client.quota_exhausted:
            print(f"今日额度已用完，已保存 {len(cases)} 张；用 --resume {case_path} 续跑", flush=True)
            return None
        case = {
            "image": image,
            "extraction_failure": result.failure,
            "status_code": result.status_code,
            "error": result.error,
            "elapsed_seconds": max(0.0, clock() - started - client.last_wait_seconds),
        }
        if result.invoice is not None:
            case["model_values"] = result.invoice.model_dump(mode="json")
            case["checks"] = compare_invoice(label, result.invoice)
        cases.append(case)
        if case_path is not None:
            case_path.parent.mkdir(parents=True, exist_ok=True)
            with case_path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(case, ensure_ascii=False) + "\n")
        print(f"[{index}/{len(labels)}] {image}: {'完成' if result.invoice else '抽取失败'}", flush=True)
    return summarize(cases, labels, client.model, prompt)


def summarize(cases: list[dict], labels: list[dict], model: str, prompt: str) -> dict:
    """分母只含有标注值且模型成功抽取的发票。"""
    expected = {label["image"]: label for label in labels}
    sources = {label.get("label_source", "ernie") for label in labels}
    if len(sources) != 1:
        raise ValueError("一次评测只能使用同一种标注来源")
    source = sources.pop()
    metric_name = "人工标注准确率" if source == "human" else "与文心标注一致率"
    successful = [case for case in cases if "checks" in case]
    counts = {field: sum(case["checks"][field] is not None for case in successful) for field in FIELDS}
    matches = {field: sum(case["checks"][field] is True for case in successful) for field in FIELDS}
    complete = sum(all(value is not False for value in case["checks"].values()) for case in successful)
    disagreements = [
        {"image": case["image"], "field": field, "model_value": case["model_values"][field],
         "label_value": expected[case["image"]][field], "human_value": ""}
        for case in successful for field, match in case["checks"].items() if match is False
    ]
    return {
        "model": model,
        "prompt": prompt,
        "label_source": source,
        "metric_name": metric_name,
        "total": len(cases),
        "extracted": len(successful),
        "call_failures": sum(case["extraction_failure"] == "call" for case in cases),
        "validation_failures": sum(case["extraction_failure"] == "validation" for case in cases),
        "field_scores": {field: matches[field] / counts[field] if counts[field] else None for field in FIELDS},
        "field_counts": counts,
        "field_matches": matches,
        "invoice_score": complete / len(successful) if successful else None,
        "complete": complete,
        "average_seconds": sum(case["elapsed_seconds"] for case in cases) / len(cases) if cases else None,
        "disagreements": disagreements,
        "cases": cases,
    }


def save_results(result: dict, output_dir: Path, stamp: str, case_path: Path) -> tuple[Path, Path]:
    """保存汇总 JSON 和留空 human_value 的分歧 CSV。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"real_{stamp}.json"
    csv_path = output_dir / f"real_disagreements_{stamp}.csv"
    result["case_file"] = str(case_path)
    result["disagreement_file"] = str(csv_path)
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    label_column = "wenxin_value" if result["label_source"] == "ernie" else "human_label_value"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=("image", "field", "model_value", label_column, "human_value"))
        writer.writeheader()
        writer.writerows({**{key: row[key] for key in ("image", "field", "model_value", "human_value")},
                          label_column: row["label_value"]} for row in result["disagreements"])
    return json_path, csv_path


# ---------- 命令入口 ----------

def main(argv: list[str] | None = None) -> int:
    """默认读取本地真实发票标注；只有运行此命令才创建 Gemini 客户端。"""
    parser = argparse.ArgumentParser(description="评测真实发票与人工或文心标注的一致率")
    root = Path(__file__).resolve().parents[1]
    parser.add_argument("--labels", type=Path, default=root / "data/real/zzsptfp/labels.jsonl")
    parser.add_argument("--image-dir", type=Path, help="按标签中的文件名改用此目录下的图片")
    parser.add_argument("--prompt", choices=tuple(PROMPTS), default="v3")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--interval", type=float, default=4.0)
    args = parser.parse_args(argv)
    labels = [json.loads(line) for line in args.labels.read_text("utf-8").splitlines()][:args.limit]
    if not labels:
        print("没有可评测的发票")
        return 1
    gemini = create_client(model=args.model)
    client = RateLimitedClient(gemini, interval=args.interval)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = root / "eval/results"
    case_path = args.resume or output_dir / f"real_{stamp}.jsonl"
    cache = ExtractionCache(args.cache) if args.cache else None
    result = evaluate(labels, root, client, args.prompt, cache, case_path, read_cases(args.resume),
                      image_dir=args.image_dir)
    if result is None:
        return 1
    json_path, csv_path = save_results(result, output_dir, stamp, case_path)
    print(f"评测 {result['total']} 张：成功抽取 {result['extracted']} 张，调用失败 {result['call_failures']} 张，校验失败 {result['validation_failures']} 张")
    for field in FIELDS:
        score = result["field_scores"][field]
        print(f"{field} {result['metric_name']}：{result['field_matches'][field]}/{result['field_counts'][field]} ({score:.1%})" if score is not None else f"{field}：无可比较标注")
    score = result["invoice_score"]
    print(f"全部已标字段一致的发票占比：{result['complete']}/{result['extracted']} ({score:.1%})" if score is not None else "没有成功抽取的发票")
    print(f"平均耗时：{result['average_seconds']:.2f} 秒；结果：{json_path}；分歧清单：{csv_path}")
    return 0 if result["extracted"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
