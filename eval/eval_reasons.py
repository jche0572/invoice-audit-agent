"""评测保存的审核理由质量。

输入 eval_audit 的 JSON 结果和判断模型，输出评分 JSON、人工抽查 CSV 与中文统计。
"""

import argparse
import csv
import json
import os
import random
from pathlib import Path

from pydantic import BaseModel, Field

from app.llm import create_client
from eval.eval_extraction import append_case, print_quota_exhausted, read_cases
from eval.rate_limit import DailyQuotaExceeded, RateLimitedClient


# ---------- 评分结构 ----------


class ReasonScore(BaseModel):
    """只评价理由，不允许修改代码给出的审核结论。"""

    accurate: int = Field(ge=1, le=5, description="理由是否与代码发现和条款一致")
    cites_policy: bool = Field(description="理由是否正确引用对应条款")
    clear: int = Field(ge=1, le=5, description="是否清楚易懂")
    comment: str = Field(description="简短评分说明")


def score_reasons(cases: list[dict], client: RateLimitedClient,
                  case_path: Path | None = None, prior_cases: list[dict] | None = None) -> dict | None:
    """逐张把代码发现和理由交给评分模型。"""
    scored = list(prior_cases or [])
    done = {row["claim_id"] for row in scored}
    for case in cases:
        if case["claim_id"] in done:
            continue
        prompt = "请仅评价理由质量，不改变审核结论。准确性与清晰度各打 1–5 分，返回 ReasonScore JSON。\n"
        if not case.get("cited_policies"):
            prompt += "本案没有代码发现，无需引用条款；请判断解释是否符合未发现违规的事实。\n"
        prompt += json.dumps({key: case.get(key) for key in (
            "claim_id", "actual_decision", "summary", "reasons", "findings", "cited_policies", "policy_texts")}, ensure_ascii=False)
        try:
            score = ReasonScore.model_validate_json(client.generate_json(prompt, ReasonScore))
        except DailyQuotaExceeded:
            print_quota_exhausted(case_path, len(scored))
            return None
        if client.quota_exhausted:
            print_quota_exhausted(case_path, len(scored))
            return None
        row = {"claim_id": case["claim_id"], "decision": case["actual_decision"],
               "expected_decision": case.get("expected_decision", case["actual_decision"]),
               "has_findings": bool(case.get("cited_policies")),
               "reasons": case.get("reasons", []), **score.model_dump()}
        scored.append(row)
        append_case(case_path, row)
        print(f"{case['claim_id']} 理由准确 {score.accurate}/5，清晰 {score.clear}/5", flush=True)
    count = len(scored)
    cited_cases = [row for row in scored if row["has_findings"]]
    per_decision = {}
    for decision in ("approve", "reject", "human_review"):
        group = [row for row in scored if row["expected_decision"] == decision]
        if group:
            per_decision[decision] = {
                "count": len(group),
                "avg_reason_score": sum((row["accurate"] + row["clear"]) / 2 for row in group) / len(group),
                "avg_accurate": sum(row["accurate"] for row in group) / len(group),
                "avg_clear": sum(row["clear"] for row in group) / len(group),
            }
        else:
            per_decision[decision] = {"count": 0, "avg_reason_score": None, "avg_accurate": None, "avg_clear": None}
    return {"model": client.model, "total": count,
            "avg_reason_score": sum((row["accurate"] + row["clear"]) / 2 for row in scored) / count if count else None,
            "avg_accurate": sum(row["accurate"] for row in scored) / count if count else None,
            "avg_clear": sum(row["clear"] for row in scored) / count if count else None,
            "policy_citation_denominator": len(cited_cases),
            "policy_citation_rate": sum(row["cites_policy"] for row in cited_cases) / len(cited_cases) if cited_cases else None,
            "per_expected_decision": per_decision,
            "lowest": sorted(scored, key=lambda row: (row["accurate"] + row["clear"], row["claim_id"]))[:5],
            "cases": scored}


# ---------- 保存与命令入口 ----------


def save_review_csv(path: Path, scored: list[dict], sample: int) -> None:
    """抽样给人工复查，评分列留空以免模型分数影响人工判断。"""
    chosen = random.Random(42).sample(scored, min(sample, len(scored)))
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=["claim_id", "decision", "reasons", "judge_accurate",
                                                   "judge_cites_policy", "judge_clear", "judge_comment", "人工评分"])
        writer.writeheader()
        for row in chosen:
            writer.writerow({"claim_id": row["claim_id"], "decision": row["decision"],
                             "reasons": "；".join(row["reasons"]), "judge_accurate": row["accurate"],
                             "judge_cites_policy": row["cites_policy"], "judge_clear": row["clear"],
                             "judge_comment": row["comment"], "人工评分": ""})


def main(argv: list[str] | None = None) -> int:
    """读取审核结果，评分并保存人工抽查表。"""
    parser = argparse.ArgumentParser(description="评测审核理由质量")
    parser.add_argument("result", type=Path, help="eval_audit 保存的 JSON")
    parser.add_argument("--model", help="评分模型，默认 GEMINI_JUDGE_MODEL 或 GEMINI_MODEL")
    parser.add_argument("--interval", type=float, default=4.0)
    parser.add_argument("--sample", type=int, default=10, help="人工抽查 CSV 的随机样本数")
    parser.add_argument("--resume", type=Path, help="已有逐张理由评分 JSONL 结果")
    args = parser.parse_args(argv)
    source = json.loads(args.result.read_text("utf-8"))
    client = RateLimitedClient(create_client(model=args.model or os.getenv("GEMINI_JUDGE_MODEL")), interval=args.interval)
    case_path = args.resume or args.result.with_name(args.result.stem + "_reasons.jsonl")
    result = score_reasons(source["cases"], client, case_path, read_cases(args.resume))
    if result is None:
        return 1
    result_path = args.result.with_name(args.result.stem + "_reasons.json")
    csv_path = args.result.with_name(args.result.stem + "_review.csv")
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    save_review_csv(csv_path, result["cases"], args.sample)
    source["avg_reason_score"] = result["avg_reason_score"]
    args.result.write_text(json.dumps(source, ensure_ascii=False, indent=2), encoding="utf-8")
    citation = (f"{result['policy_citation_rate']:.1%}" if result["policy_citation_rate"] is not None else "无适用案例")
    print(f"理由平均分：{result['avg_reason_score']:.2f}/5；条款引用率：{citation}"
          f"（有检查发现 {result['policy_citation_denominator']} 张）")
    for decision, scores in result["per_expected_decision"].items():
        if scores["count"]:
            print(f"  期望 {decision}：{scores['count']} 张，理由均分 {scores['avg_reason_score']:.2f}/5，"
                  f"准确 {scores['avg_accurate']:.2f}/5，清晰 {scores['avg_clear']:.2f}/5")
        else:
            print(f"  期望 {decision}：0 张，无样本")
    print("最低评分：" + "、".join(row["claim_id"] for row in result["lowest"]))
    print(f"评分结果：{result_path}；人工抽查：{csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
