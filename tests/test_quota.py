"""离线验证每日额度中断、每分钟重试及失败记录续跑。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.schemas import Invoice
from data.generate import generate
from eval.eval_audit import evaluate_audits, summarize_audits
from eval.eval_extraction import evaluate_pairs, load_pairs, read_cases, summarize_extraction
from eval.eval_reasons import ReasonScore, score_reasons
from eval.rate_limit import DailyQuotaExceeded, RateLimitedClient, is_daily_quota_error


class Fake429(Exception):
    """模拟带状态码与配额说明的模型异常。"""

    code = 429


class FakeClient:
    """按顺序返回离线响应或抛出异常。"""

    model = "fake"

    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = 0

    def generate_json(self, prompt, schema, pdf_bytes=None):
        self.calls += 1
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


def test_daily_quota_stops_without_sleep() -> None:
    """按日 429 立刻停止，普通 429 仍等待并重试。"""
    daily = Fake429("GenerateRequestsPerDay limit")
    assert is_daily_quota_error(daily)
    assert is_daily_quota_error(Fake429("quota exceeded per day"))
    assert not is_daily_quota_error(Fake429("requests per minute"))
    waits = []
    client = RateLimitedClient(FakeClient([daily]), interval=0, sleep=waits.append)
    with pytest.raises(DailyQuotaExceeded):
        client.generate_json("", Invoice)
    assert client.quota_exhausted
    assert waits == []

    underlying = FakeClient([Fake429("requests per minute"), "ok"])
    client = RateLimitedClient(underlying, interval=0, sleep=waits.append)
    assert client.generate_json("", Invoice) == "ok"
    assert not client.quota_exhausted
    assert underlying.calls == 2
    assert waits == [30]


def test_extraction_quota_saves_only_completed(tmp_path: Path, monkeypatch, capsys) -> None:
    """抽取入口吞掉异常后，评测仍从标志发现额度耗尽。"""
    data_dir = tmp_path / "data"
    generate(2, 8, 0, data_dir)
    pairs = load_pairs(data_dir, None)
    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda path: "发票文本")
    underlying = FakeClient([pairs[0][1].invoice.model_dump_json(), Fake429("PerDay quota")])
    waits = []
    client = RateLimitedClient(underlying, interval=0, sleep=waits.append)
    path = tmp_path / "cases.jsonl"
    result = evaluate_pairs(pairs, data_dir, client, lambda: 0, case_path=path)
    assert result is None
    assert client.quota_exhausted
    assert waits == []
    assert [row["claim_id"] for row in read_cases(path)] == [pairs[0][0].claim_id]
    assert f"已保存 1 张，用 --resume {path} 明天续跑" in capsys.readouterr().out


def test_audit_quota_discards_current_case(tmp_path: Path, monkeypatch) -> None:
    """完整图即使返回复核报告，额度标志也阻止当前记录落盘。"""
    generate(2, 8, 0, tmp_path / "data")
    pairs = load_pairs(tmp_path / "data", None)

    class Graph:
        def __init__(self, client):
            self.client = client

        def invoke(self, state):
            try:
                self.client.generate_json("", Invoice)
            except DailyQuotaExceeded:
                pass
            return {"report": None}

    monkeypatch.setattr("eval.eval_audit.build_graph", lambda client, prompt_version: Graph(client))
    client = RateLimitedClient(FakeClient([Fake429("per day")]), interval=0, sleep=lambda _: pytest.fail("不应等待"))
    path = tmp_path / "audit.jsonl"
    assert evaluate_audits(pairs, tmp_path / "data", {}, client, case_path=path) is None
    assert not path.exists()


def test_resume_retries_failed_latest_and_deduplicates(tmp_path: Path, monkeypatch) -> None:
    """旧失败行重新跑，汇总只使用同一报销单的最新成功行。"""
    data_dir = tmp_path / "data"
    generate(2, 8, 0, data_dir)
    pairs = load_pairs(data_dir, None)
    first, second = (pair[0].claim_id for pair in pairs)
    checks = {field: True for field in Invoice.model_fields}
    path = tmp_path / "cases.jsonl"
    old = [
        {"claim_id": first, "variant": "easy", "checks": checks},
        {"claim_id": second, "variant": "easy", "failure": "call", "error": "模型调用失败：429"},
    ]
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in old))
    calls = []

    def fake_extract(pdf_path, client):
        from app.schemas import ExtractionResult
        calls.append(pdf_path)
        return ExtractionResult(invoice=pairs[1][1].invoice, source="text", raw_text="", error=None, attempts=1)

    monkeypatch.setattr("eval.eval_extraction.extract_invoice", fake_extract)
    result = evaluate_pairs(pairs, data_dir, RateLimitedClient(object(), interval=0),
                            lambda: 0, case_path=path, prior_cases=read_cases(path))
    assert len(calls) == 1
    assert result["total"] == 2
    assert [row["claim_id"] for row in read_cases(path)] == [first, second]
    assert summarize_extraction(read_cases(path), "fake")["total"] == 2

    audit_rows = [
        {"claim_id": first, "expected_decision": "approve", "actual_decision": "human_review",
         "expected_policies": [], "actual_policies": [], "judge_source": "template",
         "review_reason": "模型调用失败：429"},
        {"claim_id": first, "expected_decision": "approve", "actual_decision": "approve",
         "expected_policies": [], "actual_policies": [], "judge_source": "llm",
         "review_reason": None},
    ]
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in audit_rows))
    assert summarize_audits(read_cases(path), "fake")["total"] == 1


def test_audit_resume_retries_failed_review(tmp_path: Path, monkeypatch) -> None:
    """审核续跑忽略旧的模型调用失败复核结果。"""
    generate(1, 8, 0, tmp_path / "data")
    pairs = load_pairs(tmp_path / "data", None)
    claim, label = pairs[0]
    path = tmp_path / "audit.jsonl"
    path.write_text(json.dumps({"claim_id": claim.claim_id,
                                "review_reason": "模型调用失败：429"}, ensure_ascii=False) + "\n")
    calls = []

    class Graph:
        def invoke(self, state):
            calls.append(state["claim"].claim_id)
            return {"report": SimpleNamespace(
                decision=label.expected_decision,
                baseline_decision=label.expected_decision,
                cited_policies=label.violated_policies,
                judge_source="llm",
                review_reason=None,
                extraction=SimpleNamespace(failure=None),
                summary="完成",
                reasons=[],
                findings=[],
                policy_texts={},
            )}

    monkeypatch.setattr("eval.eval_audit.build_graph", lambda client, prompt_version: Graph())
    result = evaluate_audits(pairs, tmp_path / "data", {}, RateLimitedClient(object(), interval=0),
                             case_path=path, prior_cases=read_cases(path))
    assert calls == [claim.claim_id]
    assert result["total"] == 1
    assert result["cases"][0]["extraction_failure"] is None
    assert len(path.read_text().splitlines()) == 2


def test_read_cases_retries_new_call_failure(tmp_path: Path) -> None:
    """新版审核记录用失败类型识别续跑，校验失败仍保留。"""
    path = tmp_path / "audit.jsonl"
    rows = [
        {"claim_id": "A", "extraction_failure": "call", "review_reason": "发票自动识别暂时不可用，本单已转人工复核。"},
        {"claim_id": "B", "extraction_failure": "validation", "review_reason": "发票自动识别结果不完整，本单已转人工复核。"},
    ]
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    assert [row["claim_id"] for row in read_cases(path)] == ["B"]


def test_reasons_quota_keeps_completed_scores(tmp_path: Path) -> None:
    """理由评分按条写入，额度耗尽时不生成汇总。"""
    score = ReasonScore(accurate=5, cites_policy=True, clear=5, comment="清楚")
    client = RateLimitedClient(FakeClient([score.model_dump_json(), Fake429("PerDay")]),
                               interval=0, sleep=lambda _: pytest.fail("不应等待"))
    cases = [{"claim_id": key, "actual_decision": "approve"} for key in ("A", "B")]
    path = tmp_path / "reasons.jsonl"
    assert score_reasons(cases, client, case_path=path) is None
    assert [row["claim_id"] for row in read_cases(path)] == ["A"]
