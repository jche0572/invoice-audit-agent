"""评测真实发票关键字段交叉核对的召回率、误报率与额外调用。

逐张保存结果供续跑；只把有人工值且首次抽取成功的字段计入分母。
"""

import argparse
import json
from datetime import datetime
from pathlib import Path

from app.extraction.cache import ExtractionCache
from app.extraction.crosscheck import crosscheck
from app.extraction.extract import extract_invoice
from app.llm import create_client
from eval.eval_real import compare_field, read_cases
from eval.rate_limit import RateLimitedClient


# ---------- 逐张评测 ----------

FIELDS = ("invoice_no", "total_amount")
PATHS = ("invoice_no_large", "invoice_no_small", "invoice_no_between_locations",
         "total_amount_lowercase", "total_amount_uppercase", "total_amount_between_forms")


def evaluate(labels: list[dict], root: Path, client: RateLimitedClient, prompt: str = "v3",
             cache: ExtractionCache | None = None, case_path: Path | None = None,
             prior_cases: list[dict] | None = None, image_dir: Path | None = None) -> dict | None:
    """比较交叉核对报警与人工标注，调用故障保留为不可核验。"""
    selected = {label["image"]: label for label in labels}
    cases = [case for case in (prior_cases or []) if case["image"] in selected
             and case.get("extraction_failure") != "call"
             and all("checks" in item for item in case.get("fields", {}).values())]
    done = {case["image"] for case in cases}
    for label in labels:
        image = label["image"]
        if image in done:
            continue
        path = image_dir / Path(image).name if image_dir else root / image
        extraction = extract_invoice(path, client, prompt, cache)
        if client.quota_exhausted:
            return None
        case = {"image": image, "extraction_failure": extraction.failure, "extra_calls": 0, "fields": {}}
        if extraction.invoice is not None:
            result = crosscheck(extraction, path, client)
            case["extra_calls"] = 1 if extraction.source != "text" else 0
            for field in FIELDS:
                item = result.fields[field]
                correct = compare_field(field, label.get(field), getattr(extraction.invoice, field))
                case["fields"][field] = {"correct": correct,
                    "alarm": item.cannot_verify or item.consistent is False,
                    "first": item.first, "second": item.second, "checks": item.checks,
                    "source": item.source}
        if client.quota_exhausted:
            return None
        cases.append(case)
        if case_path is not None:
            case_path.parent.mkdir(parents=True, exist_ok=True)
            with case_path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(case, ensure_ascii=False) + "\n")
    scored = [item for case in cases for item in case["fields"].values() if item["correct"] is not None]
    wrong = [item for item in scored if not item["correct"]]
    correct = [item for item in scored if item["correct"]]
    caught = sum(item["alarm"] for item in wrong)
    alarms = sum(item["alarm"] for item in correct)
    path_caught = {path: sum(item["checks"].get(path) is False for item in wrong) for path in PATHS}
    return {"total": len(cases), "wrong_fields": len(wrong), "caught_fields": caught,
            "recall": caught / len(wrong) if wrong else None,
            "correct_fields": len(correct), "false_alarms": alarms,
            "false_positive_rate": alarms / len(correct) if correct else None,
            "extra_calls": sum(case["extra_calls"] for case in cases),
            "path_caught": path_caught, "cases": cases}


# ---------- 命令入口 ----------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="评测关键字段交叉核对")
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--image-dir", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--interval", type=float, default=4.0)
    parser.add_argument("--prompt", default="v3")
    args = parser.parse_args(argv)
    labels = [json.loads(line) for line in args.labels.read_text("utf-8").splitlines()][:args.limit]
    if not labels:
        print("没有可评测的发票")
        return 1
    client = RateLimitedClient(create_client(model=args.model), interval=args.interval)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = Path(__file__).resolve().parent / "results"
    case_path = args.resume or output_dir / f"crosscheck_{stamp}.jsonl"
    prior = read_cases(args.resume)
    result = evaluate(labels, Path(__file__).resolve().parents[1], client, args.prompt,
                      ExtractionCache(args.cache) if args.cache else None, case_path, prior, args.image_dir)
    if result is None:
        print(f"调用中断，逐张结果已保存在 {case_path}；用 --resume 续跑")
        return 1
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = output_dir / f"crosscheck_{stamp}.json"
    result["case_file"] = str(case_path)
    summary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"错误字段检出 {result['caught_fields']}/{result['wrong_fields']}；正确字段误报 {result['false_alarms']}/{result['correct_fields']}；额外调用 {result['extra_calls']}；结果：{summary}")
    print("各路径检出：" + "、".join(f"{path} {count}" for path, count in result["path_caught"].items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
