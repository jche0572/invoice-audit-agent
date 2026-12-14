"""逐张评测完整 LangGraph 报销核对流程。

输入生成器的报销单、PDF 和标准答案，输出结论、条款、漏拦与混淆矩阵。
"""

import argparse
import json
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any

from app.extraction.cache import ExtractionCache
from app.extraction.extract import PROMPTS
from app.graph.audit import build_graph
from app.llm import GeminiClient
from app.schemas import AuditReport, Claim, Decision, Label
from app.tools.duplicate_check import load_history
from eval.eval_extraction import append_case, load_pairs, print_quota_exhausted, read_cases
from eval.rate_limit import MAX_RATE_LIMIT_RETRIES, RATE_LIMIT_WAIT_SECONDS, RateLimitedClient


# ---------- 逐张评测 ----------


def evaluate_audits(
    pairs: list[tuple[Claim, Label]],
    data_dir: Path,
    history: dict[str, str],
    client: RateLimitedClient,
    prompt_version: str = "v1",
    case_path: Path | None = None,
    prior_cases: list[dict[str, Any]] | None = None,
    cache: ExtractionCache | None = None,
    crosscheck_enabled: bool = True,
) -> dict[str, Any] | None:
    """运行完整图并记录结论、条款、升级和漏拦情况。"""
    print(f"使用模型 {client.model}，共 {len(pairs)} 张发票", flush=True)
    options = {"prompt_version": prompt_version}
    if cache is not None:
        options["cache"] = cache
    if not crosscheck_enabled:
        options["crosscheck_enabled"] = False
    graph = build_graph(client, **options)
    cases = list(prior_cases or [])
    done = {case["claim_id"] for case in cases}
    for index, (claim, label) in enumerate(pairs, start=1):
        if claim.claim_id in done:
            continue
        client.on_retry = lambda retry, index=index, claim_id=claim.claim_id: print(
            f"[{index}/{len(pairs)}] {claim_id} 被限流，{RATE_LIMIT_WAIT_SECONDS} 秒后重试"
            f"（{retry}/{MAX_RATE_LIMIT_RETRIES}）", flush=True,
        )
        report: AuditReport = graph.invoke(
            {"claim": claim, "pdf_path": data_dir / claim.invoice_file, "history": history}
        )["report"]
        if client.quota_exhausted:
            print_quota_exhausted(case_path, len(cases))
            return None
        case = {
            "claim_id": claim.claim_id,
            "variant": label.variant,
            "expected_decision": label.expected_decision.value,
            "actual_decision": report.decision.value,
            "expected_policies": label.violated_policies,
            "actual_policies": report.cited_policies,
            "judge_source": report.judge_source,
            "review_reason": report.review_reason,
            "extraction_failure": report.extraction.failure,
            "extraction_cached": getattr(report.extraction, "cached", False),
            "invoice_matches_label": getattr(report.extraction, "invoice", None) == label.invoice,
            "summary": report.summary,
            "reasons": report.reasons,
            "findings": [finding.model_dump(mode="json") for finding in report.findings],
            "cited_policies": report.cited_policies,
            "policy_texts": report.policy_texts,
            "escalated": report.baseline_decision == Decision.APPROVE and report.decision == Decision.HUMAN_REVIEW,
        }
        if getattr(report, "stats", None) is not None:
            case.update(
                seconds=report.stats.total_seconds,
                llm_calls=report.stats.llm_calls,
                input_tokens=report.stats.input_tokens,
                output_tokens=report.stats.output_tokens,
                steps=[step.model_dump() for step in report.stats.steps],
            )
        cases.append(case)
        append_case(case_path, case)
        mark = "✓" if case["expected_decision"] == case["actual_decision"] and set(case["expected_policies"]) == set(case["actual_policies"]) else "✗"
        print(f"[{index}/{len(pairs)}] {claim.claim_id} {report.decision.value} {mark} "
              f"{','.join(report.cited_policies) or '-'}", flush=True)
    result = summarize_audits(cases, client.model, prompt_version, data_dir)
    if cache is not None:
        result["cache_hits"] = sum(case.get("extraction_cached", False) for case in cases)
    return result


def summarize_audits(cases: list[dict[str, Any]], model: str, prompt: str = "v1",
                     data_dir: Path | None = None) -> dict[str, Any]:
    """从逐张结果汇总指标，恢复运行与一次运行使用同一套公式。"""
    decisions = list(Decision)
    matrix = {expected.value: {actual.value: 0 for actual in decisions} for expected in decisions}
    for case in cases:
        matrix[case["expected_decision"]][case["actual_decision"]] += 1
    total = len(cases)
    missed = [case["claim_id"] for case in cases if case["expected_decision"] == "reject" and case["actual_decision"] == "approve"]
    variant_accuracy = {
        variant: sum(c["expected_decision"] == c["actual_decision"] for c in cases if c.get("variant", "easy") == variant)
        / sum(c.get("variant", "easy") == variant for c in cases)
        for variant in {c.get("variant", "easy") for c in cases}
    }
    expected_policies = {p for c in cases for p in c["expected_policies"]}
    policy_recall = {
        p: sum(p in c["actual_policies"] for c in cases if p in c["expected_policies"])
        / sum(p in c["expected_policies"] for c in cases) for p in sorted(expected_policies)
    }
    per_decision = {}
    for decision in decisions:
        name = decision.value
        true_positive = matrix[name][name]
        predicted = sum(matrix[expected.value][name] for expected in decisions)
        expected = sum(matrix[name].values())
        per_decision[name] = {"precision": true_positive / predicted if predicted else None,
                              "recall": true_positive / expected if expected else None}
    expected_reject = sum(matrix["reject"].values())
    seconds = sorted(case["seconds"] for case in cases if case.get("seconds") is not None)

    def percentile(values: list[float], portion: float) -> float | None:
        if not values:
            return None
        position = (len(values) - 1) * portion
        lower = int(position)
        return values[lower] + (values[min(lower + 1, len(values) - 1)] - values[lower]) * (position - lower)

    step_seconds: dict[str, list[float]] = {}
    for case in cases:
        for step in case.get("steps", []):
            step_seconds.setdefault(step["step"], []).append(step["seconds"])
    averages = {
        field: mean(case[field] for case in cases if case.get(field) is not None)
        if any(case.get(field) is not None for case in cases) else None
        for field in ("llm_calls", "input_tokens", "output_tokens")
    }
    return {
        "model": model,
        "prompt": prompt,
        "data_dir": str(data_dir) if data_dir else None,
        "total": total,
        "avg_seconds": mean(seconds) if seconds else None,
        "p50_seconds": percentile(seconds, 0.50),
        "p95_seconds": percentile(seconds, 0.95),
        "avg_llm_calls": averages["llm_calls"],
        "avg_input_tokens": averages["input_tokens"],
        "avg_output_tokens": averages["output_tokens"],
        "avg_step_seconds": {name: mean(times) for name, times in step_seconds.items()},
        "decision_accuracy": sum(c["expected_decision"] == c["actual_decision"] for c in cases) / total if total else None,
        "policy_accuracy": sum(set(c["expected_policies"]) == set(c["actual_policies"]) for c in cases) / total if total else None,
        "confusion_matrix": matrix,
        "per_decision": per_decision,
        "miss_rate": len(missed) / expected_reject if expected_reject else None,
        "policy_recall": policy_recall,
        "variant_accuracy": variant_accuracy,
        "llm_escalations": sum(c.get("escalated", False) for c in cases),
        "template_fallbacks": sum(c["judge_source"] == "template" for c in cases),
        "missed_rejections": missed,
        "cases": cases,
    }


# ---------- 展示和保存 ----------


def print_results(result: dict[str, Any]) -> None:
    """打印准确率、混淆矩阵和期望驳回却通过的漏拦。"""
    print(f"结论准确率：{result['decision_accuracy']:.1%}；条款准确率：{result['policy_accuracy']:.1%}")
    print(f"抽取字段与标准答案一致：{sum(c.get('invoice_matches_label', False) for c in result['cases'])}/{result['total']}")
    if "cache_hits" in result:
        print(f"抽取缓存命中：{result['cache_hits']}/{result['total']}")
    print("混淆矩阵（期望 × 实际）：")
    print("期望\\实际  approve  reject  human_review")
    for expected, counts in result["confusion_matrix"].items():
        print(f"{expected:<13} {counts['approve']:<8} {counts['reject']:<7} {counts['human_review']}")
    print(f"LLM 升级：{result['llm_escalations']} 次；模板兜底：{result['template_fallbacks']} 次")
    if result.get("avg_seconds") is not None:
        print(f"平均每张耗时：{result['avg_seconds']:.3f}s；P50：{result['p50_seconds']:.3f}s；P95：{result['p95_seconds']:.3f}s")
    if result.get("avg_llm_calls") is not None:
        print(f"平均模型调用：{result['avg_llm_calls']:.2f} 次；平均 token：输入 {result['avg_input_tokens']:.1f} / 输出 {result['avg_output_tokens']:.1f}")
    for name, seconds in result.get("avg_step_seconds", {}).items():
        print(f"  {name} 平均耗时 {seconds:.3f}s")
    print("漏拦（期望驳回却通过）：" + ("、".join(result["missed_rejections"]) or "无"))
    if result["miss_rate"] is not None:
        print(f"漏拦率：{result['miss_rate']:.1%}")
    for decision, scores in result["per_decision"].items():
        precision = f"{scores['precision']:.1%}" if scores["precision"] is not None else "无分母"
        recall = f"{scores['recall']:.1%}" if scores["recall"] is not None else "无分母"
        print(f"  {decision} 精确率 {precision}，召回率 {recall}")
    print("逐条款召回率：" + "、".join(f"{policy} {rate:.1%}" for policy, rate in result["policy_recall"].items()))
    print("逐变体结论准确率：" + "、".join(f"{variant} {rate:.1%}" for variant, rate in result["variant_accuracy"].items()))


def save_results(result: dict[str, Any]) -> Path:
    """把完整流程的评测数字和逐张结果保存到 JSON。"""
    output_dir = Path(__file__).resolve().parent / "results"
    output_dir.mkdir(exist_ok=True)
    model_name = result["model"].replace("/", "-")
    output_path = output_dir / f"audit_{model_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path


# ---------- 命令入口 ----------


def main(argv: list[str] | None = None) -> int:
    """读取参数、运行完整评测并保存结果。"""
    parser = argparse.ArgumentParser(description="评测完整报销核对图")
    parser.add_argument("--n", type=int, default=20, help="只评测前 n 张发票，默认 20")
    parser.add_argument("--model", help="覆盖 .env 中的 GEMINI_MODEL")
    parser.add_argument("--interval", type=float, default=4.0, help="相邻 LLM 调用的最小间隔（秒），默认 4 秒")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parents[1] / "data" / "generated")
    parser.add_argument("--prompt", choices=tuple(PROMPTS), default="v1")
    parser.add_argument("--resume", type=Path, help="已有逐张 JSONL 结果")
    parser.add_argument("--cache", type=Path, help="启用抽取缓存并指定 SQLite 文件")
    parser.add_argument("--no-crosscheck", action="store_true", help="关闭 P14，便于评测对比")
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
    history = load_history(data_dir / "reimbursed_history.json")
    # 包在客户端外层，抽取和判断两次调用共用间隔；单张审核无需限速。
    client = RateLimitedClient(gemini, interval=args.interval)
    case_path = args.resume or Path(__file__).resolve().parent / "results" / f"audit_{client.model.replace('/', '-')}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jsonl"
    cache = ExtractionCache(args.cache) if args.cache else None
    result = evaluate_audits(pairs, data_dir, history, client, args.prompt, case_path, read_cases(args.resume),
                             cache, crosscheck_enabled=not args.no_crosscheck)
    if result is None:
        return 1
    result["case_file"] = str(case_path)
    result["crosscheck_enabled"] = not args.no_crosscheck
    print_results(result)
    print(f"结果已保存：{save_results(result)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
