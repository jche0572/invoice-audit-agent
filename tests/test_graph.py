"""离线验证 LangGraph 报销核对的路由、权限边界和标准答案一致性。

用假客户端返回 Invoice 与 Judgment JSON，不调用真实模型或渲染 PDF。
"""

import random
from pathlib import Path

import pytest
from pydantic import BaseModel

from app.graph.audit import audit_claim, build_graph
from app.graph.nodes import human_review_node
from app.llm import TokenUsage
from app.schemas import AuditReport, Claim, Decision, ErrorType, ExtractionResult, Invoice, Judgment, Label
from data.generate import build_sample, new_invoice_no
from eval.eval_audit import evaluate_audits, print_results, summarize_audits
from eval.eval_extraction import read_cases
from eval.rate_limit import RateLimitedClient


# ---------- 假客户端与样本 ----------


class FakeClient:
    """按请求的 schema 分别返回发票字段或判断理由。"""

    def __init__(self, invoice: Invoice, escalate: bool = False, reason: str | None = None) -> None:
        """保存预设发票和是否建议人工复核。"""
        self.model = "fake"
        self.invoice = invoice
        self.escalate = escalate
        self.reason = reason
        self.invoice_error: Exception | None = None
        self.judge_error: Exception | None = None
        self.judge_json: str | None = None
        self.calls: list[type[BaseModel]] = []

    def generate_json(self, prompt: str, schema: type[BaseModel], pdf_bytes: bytes | None = None) -> str:
        """记录 schema，并返回对应的离线 JSON。"""
        self.calls.append(schema)
        if schema is Invoice:
            if self.invoice_error is not None:
                raise self.invoice_error
            return self.invoice.model_dump_json()
        if schema is Judgment:
            if self.judge_error is not None:
                raise self.judge_error
            if self.judge_json is not None:
                return self.judge_json
            policies = [part.split('"')[0] for part in prompt.split('"policy": "')[1:]]
            return Judgment(
                summary="已按制度核对报销单。",
                reasons=[f"{policy}：依据条款处理" for policy in policies],
                escalate=self.escalate,
                escalate_reason=self.reason,
            ).model_dump_json()
        raise AssertionError(f"意外的输出模型：{schema}")


def sample(error: ErrorType | None = None) -> tuple[Claim, Label, dict[str, str]]:
    """生成一张报销单、标准答案和对应查重历史。"""
    rng = random.Random(7)
    used: set[str] = set()
    history_nos = [new_invoice_no(rng, used) for _ in range(10)]
    claim, label = build_sample(1, error, rng, used, history_nos)
    history = {no: f"H{i:04d}" for i, no in enumerate(history_nos)}
    return claim, label, history


@pytest.fixture(autouse=True)
def readable_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    """让抽取入口读取虚构文本，以便用 build_sample 跑图而不渲染 PDF。"""
    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda path: "样例发票文本")


# ---------- 图的路由和结论边界 ----------


def test_clean_sample_approves() -> None:
    """干净报销单应通过，且不需要人工复核。"""
    claim, label, history = sample()
    client = FakeClient(label.invoice)
    report = audit_claim(claim, Path("unused.pdf"), client, history)
    assert report.decision == Decision.APPROVE
    assert report.baseline_decision == Decision.APPROVE
    assert report.needs_review is False
    assert report.cited_policies == []
    assert client.calls == [Invoice, Judgment]


def test_graph_tracks_calls_tokens_and_steps() -> None:
    """完整图按实际经过的节点汇总每次模型响应。"""
    claim, label, history = sample()

    class UsageClient(FakeClient):
        def generate_json(self, prompt, schema, pdf_bytes=None):
            result = super().generate_json(prompt, schema, pdf_bytes)
            self.last_usage = TokenUsage(10 if schema is Invoice else 20, 3 if schema is Invoice else 4)
            return result

    client = UsageClient(label.invoice)
    report = audit_claim(claim, Path("unused.pdf"), client, history)
    assert report.stats is not None
    assert report.stats.llm_calls == len(client.calls) == 2
    assert (report.stats.input_tokens, report.stats.output_tokens) == (30, 7)
    assert [step.step for step in report.stats.steps] == ["extract", "crosscheck", "check", "judge", "auto_decision", "report"]
    assert sum(step.seconds for step in report.stats.steps) == report.stats.total_seconds


def test_extraction_retry_tracks_both_calls() -> None:
    """字段校验失败后重试一次，抽取步骤应记两次调用。"""
    claim, label, history = sample()

    class RetryClient(FakeClient):
        def generate_json(self, prompt, schema, pdf_bytes=None):
            if schema is Invoice and Invoice not in self.calls:
                self.calls.append(schema)
                self.last_usage = TokenUsage(2, 1)
                return "bad json"
            result = super().generate_json(prompt, schema, pdf_bytes)
            self.last_usage = TokenUsage(2, 1)
            return result

    client = RetryClient(label.invoice)
    report = audit_claim(claim, Path("unused.pdf"), client, history)
    assert report.stats.steps[0].llm_calls == 2
    assert report.stats.llm_calls == 3
    assert (report.stats.input_tokens, report.stats.output_tokens) == (6, 3)


def test_client_without_usage_records_zero_tokens() -> None:
    """旧假客户端没有用量字段时仍统计调用次数。"""
    claim, label, history = sample()
    report = audit_claim(claim, Path("unused.pdf"), FakeClient(label.invoice), history)
    assert report.stats.llm_calls == 2
    assert report.stats.input_tokens == report.stats.output_tokens == 0


def test_rate_limit_forwards_usage() -> None:
    """限速包装器仍让节点读到底层模型的 token 用量。"""
    claim, label, history = sample()

    class UsageClient(FakeClient):
        def generate_json(self, prompt, schema, pdf_bytes=None):
            result = super().generate_json(prompt, schema, pdf_bytes)
            self.last_usage = TokenUsage(5, 2)
            return result

    report = audit_claim(claim, Path("unused.pdf"),
                         RateLimitedClient(UsageClient(label.invoice), interval=0), history)
    assert (report.stats.input_tokens, report.stats.output_tokens) == (10, 4)


def test_mixed_eval_cases_print_stats(capsys: pytest.CaptureFixture[str]) -> None:
    """旧记录缺统计字段时，只对有数据的记录求平均。"""
    claim, label, history = sample()
    case = evaluate_audits([(claim, label)], Path("unused"), history,
                           RateLimitedClient(FakeClient(label.invoice), interval=0))["cases"][0]
    old = {key: value for key, value in case.items() if key not in
           {"seconds", "llm_calls", "input_tokens", "output_tokens", "steps"}}
    result = summarize_audits([old, case], "fake")
    print_results(result)
    output = capsys.readouterr().out
    assert "P50" in output and "P95" in output
    assert "extract 平均耗时" in output
    assert result["avg_llm_calls"] == 2
    assert AuditReport.model_validate_json(audit_claim(claim, Path("unused.pdf"),
                                                      FakeClient(label.invoice), history).model_dump_json(exclude={"stats"})).stats is None


def test_expired_sample_rejects_with_policy_text() -> None:
    """超期发票必须驳回，并附上 P01 原文。"""
    claim, label, history = sample(ErrorType.EXPIRED)
    report = audit_claim(claim, Path("unused.pdf"), FakeClient(label.invoice), history)
    assert report.decision == Decision.REJECT
    assert report.cited_policies == ["P01"]
    assert report.policy_texts["P01"].startswith("P01 报销时限")


def test_extraction_failure_skips_check_and_judge(monkeypatch: pytest.MonkeyPatch) -> None:
    """抽取失败直接转人工，不能用缺失字段做规则判断。"""
    claim, label, history = sample()
    client = FakeClient(label.invoice)
    client.invoice_error = RuntimeError("发票无法读取")

    def fail_if_checked(state: object) -> None:
        """如果错误地进入检查节点，就让测试失败。"""
        raise AssertionError("抽取失败后不应检查")

    monkeypatch.setattr("app.graph.audit.check_node", fail_if_checked)
    report = audit_claim(claim, Path("unused.pdf"), client, history)
    assert report.decision == Decision.HUMAN_REVIEW
    assert report.needs_review is True
    assert report.baseline_decision is None
    assert report.judge_source == "template"
    assert client.calls == [Invoice]
    assert report.review_reason == "发票自动识别暂时不可用，本单已转人工复核。"
    assert report.reasons == [report.review_reason]
    assert "RuntimeError" in report.extraction.error


@pytest.mark.parametrize(
    ("failure", "status_code", "error", "expected"),
    [
        ("call", 429, "Quota PerDay exceeded", "发票自动识别暂时不可用，本单已转人工复核。"),
        ("call", 503, "Service unavailable", "发票自动识别暂时不可用，本单已转人工复核。"),
        ("validation", None, "Invalid invoice fields", "发票自动识别结果不完整，本单已转人工复核。"),
        (None, None, "Unknown error", "发票自动识别结果不完整，本单已转人工复核。"),
    ],
)
def test_extraction_failure_reason_and_log(
    failure: str | None, status_code: int | None, error: str, expected: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """报告只写业务原因，服务器日志保留定位故障所需原文。"""
    claim, _, _ = sample()
    extraction = ExtractionResult(
        invoice=None,
        source="text",
        raw_text="",
        error=error,
        attempts=1,
        failure=failure,
        status_code=status_code,
    )
    update = human_review_node({"claim": claim, "extraction": extraction})
    assert update["review_reason"] == expected
    assert update["judgment"].reasons == [expected]
    assert not any(word in expected.lower() for word in ("429", "quota", "额度", "模型"))
    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "WARNING"
    assert claim.claim_id in caplog.text
    assert f"failure={failure}" in caplog.text
    assert error in caplog.text


def test_reject_cannot_be_changed_by_escalation() -> None:
    """即使 LLM 提议升级，规则驳回仍保持驳回。"""
    claim, label, history = sample(ErrorType.EXPIRED)
    client = FakeClient(label.invoice, escalate=True, reason="模型想改变结论")
    report = audit_claim(claim, Path("unused.pdf"), client, history)
    assert report.baseline_decision == Decision.REJECT
    assert report.decision == Decision.REJECT
    assert report.needs_review is False


def test_clean_sample_can_escalate() -> None:
    """只有规则通过时，LLM 才能说明疑点并升级到人工复核。"""
    claim, label, history = sample()
    client = FakeClient(label.invoice, escalate=True, reason="发票抬头疑似涂改")
    report = audit_claim(claim, Path("unused.pdf"), client, history)
    assert report.baseline_decision == Decision.APPROVE
    assert report.decision == Decision.HUMAN_REVIEW
    assert report.review_reason == "发票抬头疑似涂改"
    assert report.cited_policies == []


def test_escalation_requires_reason() -> None:
    """只有升级标记而没有具体原因时，规则通过仍保持通过。"""
    claim, label, history = sample()
    client = FakeClient(label.invoice, escalate=True, reason="  ")
    report = audit_claim(claim, Path("unused.pdf"), client, history)
    assert report.decision == Decision.APPROVE


def test_judge_failure_uses_template() -> None:
    """判断模型调用失败时，用规则发现生成模板理由并保持结论。"""
    claim, label, history = sample(ErrorType.EXPIRED)
    client = FakeClient(label.invoice)
    client.judge_error = RuntimeError("额度不足")
    report = audit_claim(claim, Path("unused.pdf"), client, history)
    assert report.decision == Decision.REJECT
    assert report.judge_source == "template"
    assert report.reasons[0].startswith("P01：")


def test_invalid_judgment_uses_template() -> None:
    """判断 JSON 未通过校验时，也要回退到带制度编号的模板。"""
    claim, label, history = sample(ErrorType.EXPIRED)
    client = FakeClient(label.invoice)
    client.judge_json = "not json"
    report = audit_claim(claim, Path("unused.pdf"), client, history)
    assert report.decision == Decision.REJECT
    assert report.judge_source == "template"
    assert report.reasons[0].startswith("P01：")


def test_empty_reasons_without_findings_are_filled() -> None:
    """模型省略通过理由时由代码补一句，来源仍记为模型。"""
    claim, label, history = sample()
    client = FakeClient(label.invoice)
    client.judge_json = Judgment(summary="通过", reasons=[], escalate=False, escalate_reason=None).model_dump_json()
    report = audit_claim(claim, Path("unused.pdf"), client, history)
    assert report.reasons == ["已核对 P01–P14 各项规则，未发现违反制度的情况"]
    assert report.judge_source == "llm"


def test_empty_reasons_with_findings_use_template() -> None:
    """有违反条款但模型漏写理由时，按发现逐条补全。"""
    claim, label, history = sample(ErrorType.EXPIRED)
    client = FakeClient(label.invoice)
    client.judge_json = Judgment(summary="驳回", reasons=[], escalate=False, escalate_reason=None).model_dump_json()
    report = audit_claim(claim, Path("unused.pdf"), client, history)
    assert report.reasons == [f"{finding.policy}：{finding.message}" for finding in report.findings]
    assert report.judge_source == "llm"


def test_invoice_number_mismatch_uses_p12() -> None:
    """LLM 读出的发票号与报销单不同，应按 P12 转人工。"""
    claim, label, history = sample()
    changed_claim = claim.model_copy(update={"invoice_no": "00000000000000000000"})
    report = audit_claim(changed_claim, Path("unused.pdf"), FakeClient(label.invoice), history)
    assert report.decision == Decision.HUMAN_REVIEW
    assert report.cited_policies == ["P12"]
    assert "P12 单据信息一致" in report.policy_texts["P12"]


# ---------- 标准答案一致性 ----------


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_graph_matches_generated_labels(seed: int) -> None:
    """多个随机种子下，整张图的结论和条款与阶段 1 标准答案一致。"""
    rng = random.Random(seed)
    used: set[str] = set()
    history_nos = [new_invoice_no(rng, used) for _ in range(10)]
    history = {no: f"H{i:04d}" for i, no in enumerate(history_nos)}
    client = FakeClient(sample()[1].invoice)
    graph = build_graph(client)
    cases: list[ErrorType | None] = [None, *ErrorType]
    for index in range(50):
        claim, label = build_sample(index, cases[index % len(cases)], rng, used, history_nos)
        client.invoice = label.invoice
        report = graph.invoke({"claim": claim, "pdf_path": Path("unused.pdf"), "history": history})["report"]
        assert report.decision == label.expected_decision, (seed, index)
        assert set(report.cited_policies) == set(label.violated_policies), (seed, index)


# ---------- 完整流程评测 ----------


def test_audit_eval_spaces_both_llm_calls() -> None:
    """同一张发票的抽取和判断两次模型调用也必须相隔 4 秒。"""
    claim, label, history = sample()
    now = [0.0]
    sleeps: list[float] = []

    def fake_sleep(seconds: float) -> None:
        """推进测试时钟，不实际等待。"""
        sleeps.append(seconds)
        now[0] += seconds

    client = RateLimitedClient(FakeClient(label.invoice), interval=4, sleep=fake_sleep, clock=lambda: now[0])
    result = evaluate_audits([(claim, label)], Path("unused"), history, client)
    assert sleeps == [4]
    assert result["decision_accuracy"] == 1.0
    assert result["policy_accuracy"] == 1.0
    assert result["confusion_matrix"]["approve"]["approve"] == 1
    assert result["cases"][0]["extraction_failure"] is None


def test_audit_eval_records_call_failure(tmp_path: Path) -> None:
    """审核结果写入失败类型，新文案的调用故障仍可续跑。"""
    claim, label, history = sample()
    client = FakeClient(label.invoice)
    client.invoice_error = RuntimeError("Quota exceeded")
    path = tmp_path / "audit.jsonl"
    result = evaluate_audits(
        [(claim, label)], Path("unused"), history,
        RateLimitedClient(client, interval=0), case_path=path,
    )
    assert result["cases"][0]["extraction_failure"] == "call"
    assert read_cases(path) == []


def test_audit_eval_lists_missed_rejections() -> None:
    """期望驳回却通过必须单列，方便优先排查漏拦。"""
    claim, label, history = sample(ErrorType.EXPIRED)
    wrong_invoice = label.invoice.model_copy(update={"issue_date": claim.submit_date})
    client = RateLimitedClient(FakeClient(wrong_invoice), interval=0, sleep=lambda seconds: None)
    result = evaluate_audits([(claim, label)], Path("unused"), history, client)
    assert result["missed_rejections"] == [claim.claim_id]
    assert result["confusion_matrix"]["reject"]["approve"] == 1


def test_rate_limit_wait_is_not_counted_as_latency() -> None:
    """限速器的等待不算进节点耗时，否则评测延迟会虚高。"""
    from app.graph.audit import CountingClient
    from eval.rate_limit import RateLimitedClient

    class Inner:
        def generate_json(self, prompt, schema, pdf_bytes=None):
            return "{}"

    clock = iter([0.0, 1.0, 5.0])
    limited = RateLimitedClient(Inner(), interval=4.0, sleep=lambda seconds: None, clock=lambda: next(clock))
    counter = CountingClient(limited)
    counter.generate_json("a", Judgment)
    counter.generate_json("b", Judgment)
    assert limited.last_wait_seconds == 3.0
    assert counter.wait_seconds == 3.0
