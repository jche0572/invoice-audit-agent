"""阶段 6 离线验证：难发票、提示词、续跑、指标和结果对比。

输入临时文件和假客户端，输出可重复的断言；不调用真实模型。
"""

import csv
import json
import random
from collections import Counter
from pathlib import Path

from app.extraction.extract import PROMPTS, extract_invoice
from app.extraction.pdf_text import read_pdf_text
from app.graph.audit import audit_claim
from app.schemas import Claim, Decision, ErrorType, Invoice, Judgment, Label
from app.tools import run_all_checks, suggest_decision
from app.tools.duplicate_check import load_history
from data.generate import chinese_amount, distractor_rows, generate, invoice_rows
from eval.compare import comparison_table
from eval.eval_audit import evaluate_audits, summarize_audits
from eval.eval_extraction import evaluate_pairs, read_cases, summarize_extraction
from eval.eval_reasons import ReasonScore, save_review_csv, score_reasons
from eval.rate_limit import RateLimitedClient


# ---------- 难发票与提示词 ----------


def test_hard_variants_render(tmp_path: Path) -> None:
    """格式扰动可读出日期，扫描件必须没有可提取文本。"""
    generate(4, 42, 0.5, tmp_path, difficulty="hard")
    claims = [Claim.model_validate_json(line) for line in (tmp_path / "claims.jsonl").read_text().splitlines()]
    labels = [Label.model_validate_json(line) for line in (tmp_path / "labels.jsonl").read_text().splitlines()]
    assert {label.variant for label in labels} == {"format", "scanned"}
    for claim, label in zip(claims, labels):
        content = read_pdf_text(tmp_path / claim.invoice_file)
        if label.variant == "scanned":
            assert content == ""
        else:
            assert "年" in content
            assert "合计金额" in content


def test_extreme_balanced_labels_match_tools(tmp_path: Path) -> None:
    """120 张极端样本覆盖全部条款；版式不改变规则真值。"""
    generate(120, 42, 0.5, tmp_path, difficulty="extreme", balanced=True)
    claims = [Claim.model_validate_json(line) for line in (tmp_path / "claims.jsonl").read_text().splitlines()]
    labels = [Label.model_validate_json(line) for line in (tmp_path / "labels.jsonl").read_text().splitlines()]
    history = load_history(tmp_path / "reimbursed_history.json")
    assert {error for label in labels for error in label.error_types} == set(ErrorType)
    error_counts = Counter(error for label in labels for error in label.error_types)
    assert min(error_counts.values()) >= 6
    assert {policy for label in labels for policy in label.violated_policies} == {f"P{i:02d}" for i in range(1, 13)}
    policy_counts = Counter(policy for label in labels for policy in label.violated_policies)
    assert all(policy_counts[f"P{i:02d}"] >= 1 for i in range(5, 9))
    assert {label.variant for label in labels} == {"blurry", "distractor", "occluded", "combined"}
    for claim, label in zip(claims, labels):
        findings = run_all_checks(label.invoice, claim, history)
        assert {finding.policy for finding in findings} == set(label.violated_policies)
        assert suggest_decision(findings) == label.expected_decision
        content = read_pdf_text(tmp_path / claim.invoice_file)
        if label.variant == "distractor":
            assert "校验码" in content and "原价" in content
            assert f"{label.invoice.total_amount:.2f}" in content
            check_no = content.split("校验码：")[-1].split()[0]
            assert check_no != label.invoice.invoice_no
        else:
            assert content == ""


def test_extreme_uppercase_rows_keep_labels_unchanged(tmp_path: Path, monkeypatch) -> None:
    """只补票面行；固定种子的报销单和标准答案逐字节不变。"""
    original_rows = distractor_rows

    def rows_without_uppercase(invoice, rng):
        return [row for row in original_rows(invoice, rng) if row[0] != "价税合计（大写）"]

    monkeypatch.setattr("data.generate.distractor_rows", rows_without_uppercase)
    before = tmp_path / "before"
    generate(12, 42, 0.5, before, difficulty="extreme")
    monkeypatch.setattr("data.generate.distractor_rows", original_rows)
    after = tmp_path / "after"
    generate(12, 42, 0.5, after, difficulty="extreme")
    for name in ("claims.jsonl", "labels.jsonl"):
        assert (before / name).read_bytes() == (after / name).read_bytes()

    claims = [Claim.model_validate_json(line) for line in (after / "claims.jsonl").read_text().splitlines()]
    labels = [Label.model_validate_json(line) for line in (after / "labels.jsonl").read_text().splitlines()]
    assert {label.variant for label in labels} == {"blurry", "distractor", "occluded", "combined"}
    invoice = next(label.invoice for label in labels if label.variant == "combined")
    upper = chinese_amount(invoice.total_amount)
    for variant in ("format", "scanned", "blurry", "occluded", "combined", "distractor"):
        assert any(upper in value for _, value in invoice_rows(invoice, variant))
    for variant in ("easy", "injection"):
        assert all(upper not in value for _, value in invoice_rows(invoice, variant))
    rows = distractor_rows(invoice, random.Random(1))
    index = next(i for i, (key, _) in enumerate(rows) if key == "价税合计（大写）")
    assert rows[index] == ("价税合计（大写）", upper)
    assert rows[index - 1][0] == "价税合计"
    distractor_claim, distractor_label = next(
        (claim, label) for claim, label in zip(claims, labels) if label.variant == "distractor"
    )
    assert f"价税合计（大写）：{chinese_amount(distractor_label.invoice.total_amount)}" in read_pdf_text(
        after / distractor_claim.invoice_file
    )


def test_prompt_v2_reaches_client(tmp_path: Path, monkeypatch) -> None:
    """v2 指令到达模型，v1 文本保持原内容。"""
    invoice = Invoice(invoice_no="0" * 20, issue_date="2026-10-01", seller="甲", buyer="乙",
                      item="*文具*笔", pre_tax_amount=100, tax_rate=0, tax_amount=0, total_amount=100)
    prompts = []

    class Client:
        def generate_json(self, prompt, schema, pdf_bytes=None):
            prompts.append(prompt)
            return invoice.model_dump_json()

    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda path: "发票文本")
    assert extract_invoice(tmp_path / "unused.pdf", Client(), "v2").invoice == invoice
    assert PROMPTS["v2"] in prompts[0]
    assert "中文大写金额" in prompts[0]


def test_audit_prompt_v2_reaches_extraction(tmp_path: Path, monkeypatch) -> None:
    """图入口也把版本传给抽取节点，判断仍按代码结果运行。"""
    from data.generate import build_sample, new_invoice_no
    rng = random.Random(7)
    used = set()
    history = [new_invoice_no(rng, used) for _ in range(10)]
    claim, label = build_sample(1, None, rng, used, history)
    prompts = []

    class Client:
        def generate_json(self, prompt, schema, pdf_bytes=None):
            prompts.append(prompt)
            if schema is Invoice:
                return label.invoice.model_dump_json()
            return Judgment(summary="通过", reasons=[], escalate=False, escalate_reason=None).model_dump_json()

    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda path: "发票文本")
    report = audit_claim(claim, tmp_path / "unused.pdf", Client(), {}, prompt_version="v2")
    assert report.decision == Decision.APPROVE
    assert "中文大写金额" in prompts[0]


# ---------- 续跑和统计 ----------


def test_extraction_resume_skips_finished(tmp_path: Path, monkeypatch) -> None:
    """已保存记录不再请求模型，新记录立即写入同一 JSONL。"""
    generate(2, 8, 0, tmp_path / "data")
    from eval.eval_extraction import load_pairs
    pairs = load_pairs(tmp_path / "data", None)
    prior = {"claim_id": pairs[0][0].claim_id, "variant": "easy",
             "checks": {field: True for field in Invoice.model_fields}}
    path = tmp_path / "cases.jsonl"
    path.write_text(json.dumps(prior) + "\n")
    calls = []

    def fake_extract(path, client):
        calls.append(path)
        from app.schemas import ExtractionResult
        return ExtractionResult(invoice=pairs[1][1].invoice, source="text", raw_text="", error=None, attempts=1)

    monkeypatch.setattr("eval.eval_extraction.extract_invoice", fake_extract)
    client = RateLimitedClient(object(), interval=0)
    result = evaluate_pairs(pairs, tmp_path / "data", client, lambda: 0, case_path=path, prior_cases=read_cases(path))
    assert len(calls) == 1
    assert result["total"] == 2
    assert len(read_cases(path)) == 2


def test_audit_metrics_and_resume(tmp_path: Path, monkeypatch) -> None:
    """精确率、召回率、漏拦率与逐条款召回按手工小样本计算。"""
    cases = [
        {"claim_id": "1", "variant": "easy", "expected_decision": "reject", "actual_decision": "approve",
         "expected_policies": ["P01"], "actual_policies": [], "judge_source": "llm"},
        {"claim_id": "2", "variant": "format", "expected_decision": "reject", "actual_decision": "reject",
         "expected_policies": ["P08"], "actual_policies": ["P08"], "judge_source": "template"},
        {"claim_id": "3", "variant": "easy", "expected_decision": "approve", "actual_decision": "approve",
         "expected_policies": [], "actual_policies": [], "judge_source": "llm"},
    ]
    result = summarize_audits(cases, "fake")
    assert result["decision_accuracy"] == 2 / 3
    assert result["miss_rate"] == 1 / 2
    assert result["per_decision"]["approve"]["precision"] == 1 / 2
    assert result["per_decision"]["reject"]["recall"] == 1 / 2
    assert result["policy_recall"] == {"P01": 0, "P08": 1}
    assert result["variant_accuracy"] == {"easy": 0.5, "format": 1}
    assert result["template_fallbacks"] == 1

    class Graph:
        def invoke(self, state):
            raise AssertionError("续跑不应重新审核")

    monkeypatch.setattr("eval.eval_audit.build_graph", lambda client, prompt_version: Graph())
    from data.generate import build_sample, new_invoice_no
    rng = random.Random(3)
    used = set()
    history = [new_invoice_no(rng, used) for _ in range(10)]
    claim, label = build_sample(1, None, rng, used, history)
    prior = {**cases[2], "claim_id": claim.claim_id}
    resumed = evaluate_audits([(claim, label)], tmp_path, {}, RateLimitedClient(object(), interval=0),
                              prior_cases=[prior])
    assert resumed["total"] == 1


def test_extraction_variant_accuracy() -> None:
    cases = [{"claim_id": "1", "variant": "format", "checks": {field: field != "seller" for field in Invoice.model_fields},
              "expected_values": {"seller": "甲"}, "actual_values": {"seller": "乙"}},
             {"claim_id": "2", "variant": "scanned", "failure": "call", "status_code": 429, "error": "limit"}]
    result = summarize_extraction(cases, "fake")
    assert result["variant_field_accuracy"]["format"]["seller"] == 0
    assert result["variant_field_accuracy"]["scanned"]["seller"] is None
    assert result["call_failures"] == 1


# ---------- 理由与对比 ----------


def test_reason_judge_and_csv(tmp_path: Path) -> None:
    class Judge:
        model = "fake-judge"

        def generate_json(self, prompt, schema, pdf_bytes=None):
            assert schema is ReasonScore
            assert "P01" in prompt
            return ReasonScore(accurate=4, cites_policy=True, clear=5, comment="清楚").model_dump_json()

    cases = [{"claim_id": "C1", "actual_decision": "reject", "summary": "驳回",
              "reasons": ["P01：超期"], "findings": [{"policy": "P01"}], "cited_policies": ["P01"]}]
    result = score_reasons(cases, RateLimitedClient(Judge(), interval=0))
    assert result["avg_reason_score"] == 4.5
    path = tmp_path / "review.csv"
    save_review_csv(path, result["cases"], 10)
    with path.open(encoding="utf-8-sig") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 1
    assert rows[0]["人工评分"] == ""


def test_reason_metrics_exclude_clean_cases_from_citation() -> None:
    """通过单不需引用条款；引用率只统计有代码发现的单据。"""
    prompts = []

    class Judge:
        model = "fake-judge"

        def generate_json(self, prompt, schema, pdf_bytes=None):
            prompts.append(prompt)
            cited = "未发现违规" not in prompt
            return ReasonScore(accurate=5 if cited else 3, cites_policy=cited,
                               clear=4, comment="可读").model_dump_json()

    cases = [
        {"claim_id": "A", "expected_decision": "approve", "actual_decision": "approve",
         "summary": "通过", "reasons": ["未发现违规"], "findings": [], "cited_policies": []},
        {"claim_id": "R", "expected_decision": "reject", "actual_decision": "reject",
         "summary": "驳回", "reasons": ["P01 超期"], "findings": [{"policy": "P01"}], "cited_policies": ["P01"]},
    ]
    result = score_reasons(cases, RateLimitedClient(Judge(), interval=0))
    assert "无需引用条款" in prompts[0]
    assert result["policy_citation_denominator"] == 1
    assert result["policy_citation_rate"] == 1
    assert result["per_expected_decision"]["approve"]["avg_reason_score"] == 3.5
    assert result["per_expected_decision"]["reject"]["avg_reason_score"] == 4.5
    assert result["per_expected_decision"]["human_review"]["count"] == 0


def test_compare_table() -> None:
    table = comparison_table([
        {"model": "a", "prompt": "v1", "total": 100, "decision_accuracy": .8,
         "miss_rate": .1, "policy_accuracy": .7, "variant_accuracy": {"easy": .9},
         "template_fallbacks": 2, "avg_reason_score": 4.2},
        {"model": "b", "prompt": "v2", "total": 100, "field_accuracy": {"seller": .9}},
    ])
    assert "80.0%" in table
    assert "10.0%" in table
    assert "4.20/5" in table
    assert "| b | v2 |" in table
