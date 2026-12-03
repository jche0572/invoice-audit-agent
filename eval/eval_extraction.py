"""逐张评测发票字段抽取与阶段 1 标准答案的一致性。

输入生成数据目录中的报销单和标签，输出字段准确率、错误例子及 JSON 结果文件。
"""

import argparse
import json
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from time import perf_counter, sleep as real_sleep
from typing import Any

from app.extraction.extract import extract_invoice
from app.llm import GeminiClient
from app.schemas import Claim, Invoice, Label
from eval.rate_limit import MAX_RATE_LIMIT_RETRIES, RATE_LIMIT_WAIT_SECONDS, RateLimitedClient


def read_cases(path: Path | None) -> list[dict[str, Any]]:
    """读取每张最新记录，新旧调用失败都留待续跑。"""
    latest = {case["claim_id"]: case for case in (
        json.loads(line) for line in path.read_text("utf-8").splitlines()
    )} if path and path.exists() else {}
    return [case for case in latest.values() if not (
        (case.get("review_reason") or "").startswith("模型调用失败")
        or (case.get("error") or "").startswith("模型调用失败")
        or case.get("extraction_failure") == "call"
    )]


def append_case(path: Path | None, case: dict[str, Any]) -> None:
    """每张完成立刻保存，供中断后续跑。"""
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(case, ensure_ascii=False) + "\n")


def print_quota_exhausted(path: Path | None, count: int) -> None:
    """提示已保存的进度和明日续跑命令。"""
    print(f"今日免费额度已用完，已保存 {count} 张，用 --resume {path} 明天续跑", flush=True)


# ---------- 字段比较 ----------

MONEY_FIELDS = {"pre_tax_amount", "tax_amount", "total_amount"}
MONEY_TOLERANCE = Decimal("0.005")


def compare_invoice(expected: Invoice, actual: Invoice) -> dict[str, bool]:
    """逐字段比较发票，金额允许 0.005 元误差，其余字段必须完全相等。"""
    result: dict[str, bool] = {}
    for field in Invoice.model_fields:
        left = getattr(expected, field)
        right = getattr(actual, field)
        # 金额按十进制比较，避免恰好 0.005 元被浮点误差误判。
        if field in MONEY_FIELDS:
            result[field] = abs(Decimal(str(left)) - Decimal(str(right))) <= MONEY_TOLERANCE
        else:
            result[field] = left == right
    return result


# ---------- 数据与评测 ----------


def load_pairs(data_dir: Path, n: int | None) -> list[tuple[Claim, Label]]:
    """读取生成器输出的报销单和标准答案。"""
    claims_path = data_dir / "claims.jsonl"
    labels_path = data_dir / "labels.jsonl"
    if not claims_path.exists() or not labels_path.exists():
        return []
    claims = [Claim.model_validate_json(line) for line in claims_path.read_text("utf-8").splitlines()]
    labels = [Label.model_validate_json(line) for line in labels_path.read_text("utf-8").splitlines()]
    return list(zip(claims, labels))[:n]


def evaluate_pairs(
    pairs: list[tuple[Claim, Label]],
    data_dir: Path,
    client: RateLimitedClient,
    clock: Callable[[], float],
    prompt_version: str = "v1",
    case_path: Path | None = None,
    prior_cases: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """逐张抽取并分开统计成功、调用失败和校验失败。"""
    print(f"使用模型 {client.model}，共 {len(pairs)} 张发票", flush=True)
    cases = list(prior_cases or [])
    done = {case["claim_id"] for case in cases}

    for index, (claim, label) in enumerate(pairs, start=1):
        if claim.claim_id in done:
            continue
        client.on_retry = lambda retry, index=index, claim_id=claim.claim_id: print(
            f"[{index}/{len(pairs)}] {claim_id} 被限流，{RATE_LIMIT_WAIT_SECONDS} 秒后重试"
            f"（{retry}/{MAX_RATE_LIMIT_RETRIES}）",
            flush=True,
        )
        started = clock()
        # 默认仍用原来的两个参数，兼容已有的离线假客户端。
        result = (extract_invoice(data_dir / claim.invoice_file, client) if prompt_version == "v1"
                  else extract_invoice(data_dir / claim.invoice_file, client, prompt_version))
        if client.quota_exhausted:
            print_quota_exhausted(case_path, len(cases))
            return None
        case: dict[str, Any] = {"claim_id": claim.claim_id, "variant": label.variant,
                                "failure": result.failure, "status_code": result.status_code,
                                "error": result.error}

        if result.invoice is None:
            cases.append(case)
            append_case(case_path, case)
            error_text = (result.error or "未知原因").replace("\n", " ")[:120]
            print(f"[{index}/{len(pairs)}] {claim.claim_id} ✗ {error_text}", flush=True)
            continue

        checks = compare_invoice(label.invoice, result.invoice)
        expected_values = label.invoice.model_dump(mode="json")
        actual_values = result.invoice.model_dump(mode="json")
        case["checks"] = checks
        case["expected_values"] = expected_values
        case["actual_values"] = actual_values
        cases.append(case)
        append_case(case_path, case)
        print(f"[{index}/{len(pairs)}] {claim.claim_id} ✓ {clock() - started:.1f}s", flush=True)
    return summarize_extraction(cases, client.model, prompt_version, data_dir)


def summarize_extraction(cases: list[dict[str, Any]], model: str, prompt: str = "v1",
                         data_dir: Path | None = None) -> dict[str, Any]:
    """从逐张记录统一计算完整运行和续跑的准确率。"""
    successful = [case for case in cases if "checks" in case]
    counts = {field: sum(case["checks"][field] for case in successful) for field in Invoice.model_fields}
    complete = sum(all(case["checks"].values()) for case in successful)
    extracted = len(successful)
    call_failures = sum(case.get("failure") == "call" for case in cases)
    validation_failures = len(cases) - extracted - call_failures
    examples = [{"claim_id": case["claim_id"], "field": field,
                 "expected": str(case["expected_values"][field]), "actual": str(case["actual_values"][field])}
                for case in successful for field, correct in case["checks"].items() if not correct]
    failures = [{key: case.get(key) for key in ("claim_id", "failure", "status_code", "error")}
                for case in cases if "checks" not in case]
    variant_accuracy = {
        variant: {field: sum(c["checks"][field] for c in group) / len(group) if group else None
                  for field in Invoice.model_fields}
        for variant in {c.get("variant", "easy") for c in cases}
        for group in [[c for c in successful if c.get("variant", "easy") == variant]]
    }
    total = len(cases)
    # 调用失败是额度或网络问题；校验失败没有字段可比，两者单独计数。
    accuracy = {field: count / extracted for field, count in counts.items()} if extracted else None
    invoice_accuracy = complete / extracted if extracted else None
    return {
        "model": model,
        "prompt": prompt,
        "data_dir": str(data_dir) if data_dir else None,
        "total": total,
        "extracted": extracted,
        "call_failures": call_failures,
        "validation_failures": validation_failures,
        "field_accuracy": accuracy,
        "invoice_accuracy": invoice_accuracy,
        "field_counts": counts,
        "variant_field_accuracy": variant_accuracy,
        "complete": complete,
        "failures": failures,
        "examples": examples,
        "cases": cases,
    }


def print_results(result: dict[str, Any]) -> None:
    """打印准确率、失败数和字段错误例子。"""
    extracted = result["extracted"]
    print(
        f"评测 {result['total']} 张：成功抽取 {extracted} 张，"
        f"调用失败 {result['call_failures']} 张，校验失败 {result['validation_failures']} 张"
    )
    if result["call_failures"]:
        print(f"有 {result['call_failures']} 张调用失败，没有计入准确率，可加大 --interval 后重跑")
    if extracted:
        print(f"整张全部正确 {result['complete']}/{extracted} ({result['invoice_accuracy']:.1%})")
        for field, count in result["field_counts"].items():
            print(f"  {field}: {count}/{extracted} ({result['field_accuracy'][field]:.1%})")
    else:
        print("没有成功抽取的发票，无法计算准确率")
    for variant, fields in result["variant_field_accuracy"].items():
        scores = "、".join(f"{field} {rate:.1%}" for field, rate in fields.items() if rate is not None)
        print(f"  {variant} 逐字段准确率：{scores or '没有成功抽取'}")
    for example in result["examples"]:
        print(f"  {example['claim_id']} {example['field']}: 期望 {example['expected']}，实际 {example['actual']}")


def save_results(result: dict[str, Any]) -> Path:
    """把评测数字与具体错误保存到 JSON 文件。"""
    output_dir = Path(__file__).resolve().parent / "results"
    output_dir.mkdir(exist_ok=True)
    model_name = result["model"].replace("/", "-")
    output_path = output_dir / f"extraction_{model_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    output_json = json.dumps(result, ensure_ascii=False, indent=2)
    output_path.write_text(output_json, encoding="utf-8")
    return output_path


# ---------- 命令入口 ----------


def main(
    argv: list[str] | None = None,
    sleep: Callable[[float], None] = real_sleep,
    clock: Callable[[], float] | None = None,
) -> int:
    """读取参数、运行字段评测并保存结果。"""
    parser = argparse.ArgumentParser(description="评测发票字段抽取")
    parser.add_argument("--n", type=int, help="只评测前 n 张发票")
    parser.add_argument("--model", help="覆盖 .env 中的 GEMINI_MODEL")
    parser.add_argument("--interval", type=float, default=4.0, help="相邻调用开始的最小间隔（秒），默认 4 秒")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parents[1] / "data" / "generated")
    parser.add_argument("--prompt", choices=["v1", "v2"], default="v1")
    parser.add_argument("--resume", type=Path, help="已有逐张 JSONL 结果")
    args = parser.parse_args(argv)
    if args.n == 0:
        print("没有可评测的发票")
        return 1
    try:
        gemini = GeminiClient(model=args.model)
    except ValueError as exc:
        print(exc)
        return 1
    data_dir = args.data_dir
    pairs = load_pairs(data_dir, args.n)
    if not pairs:
        print("没有可评测的发票")
        return 1
    clock = clock or perf_counter
    # 批量限速包在客户端外层，单张抽取函数保持无等待。
    client = RateLimitedClient(gemini, interval=args.interval, sleep=sleep, clock=clock)
    case_path = args.resume or Path(__file__).resolve().parent / "results" / f"extraction_{client.model.replace('/', '-')}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jsonl"
    result = evaluate_pairs(pairs, data_dir, client, clock, args.prompt, case_path, read_cases(args.resume))
    if result is None:
        return 1
    result["case_file"] = str(case_path)
    print_results(result)
    print(f"结果已保存：{save_results(result)}")
    return 0 if result["extracted"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
