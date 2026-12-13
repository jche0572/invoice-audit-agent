"""离线验证人工复核暂停、恢复、持久化和查重。

输入合成报销单与假客户端，输出可恢复的审核状态。
"""

from pathlib import Path
import sqlite3

import pytest
from pydantic import ValidationError

from app.graph.audit import build_graph
from app.schemas import Decision, ErrorType, ReviewInput
from app.service import AuditService
from tests.test_graph import FakeClient, sample


# ---------- 测试准备 ----------


@pytest.fixture(autouse=True)
def readable_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda path: "样例发票文本")


def service(tmp_path: Path, invoice) -> AuditService:
    return AuditService(FakeClient(invoice), tmp_path / "audit.db", tmp_path / "history.json")


# ---------- 人工复核 ----------


@pytest.mark.parametrize("decision", [Decision.APPROVE, Decision.REJECT])
def test_pause_and_resume(tmp_path: Path, decision: Decision) -> None:
    claim, label, _ = sample(ErrorType.CATEGORY_MISMATCH)
    audit = service(tmp_path, label.invoice)
    pending = audit.submit(claim, Path("unused.pdf"))
    assert pending.status == "pending_review"
    assert pending.report is None
    assert pending.pending.decision == Decision.HUMAN_REVIEW
    assert pending.pending.cited_policies == ["P10"]
    assert pending.pending.extraction.invoice == label.invoice

    done = audit.review(pending.audit_id, ReviewInput(decision=decision, reviewer="  张三  ", comment="  已核对  "))
    assert done.status == "done"
    assert done.pending is None
    assert done.report.decision == decision
    assert done.report.baseline_decision == Decision.HUMAN_REVIEW
    assert done.report.needs_review is True
    assert done.report.review.reviewer == "张三"
    assert done.report.review.comment == "已核对"
    assert done.report.review.original_decision == Decision.HUMAN_REVIEW
    assert done.report.review.reviewed_at is not None
    assert done.report.stats is not None
    assert done.report.stats.llm_calls == 2
    assert [step.step for step in done.report.stats.steps] == [
        "extract", "crosscheck", "check", "judge", "human_review", "report",
    ]
    with pytest.raises(ValueError):
        audit.review(pending.audit_id, ReviewInput(decision=decision, reviewer="张三", comment="再次提交"))


@pytest.mark.parametrize("field,value", [("decision", "human_review"), ("reviewer", " "), ("comment", " ")])
def test_invalid_review_input(field: str, value: str) -> None:
    data = {"decision": "approve", "reviewer": "张三", "comment": "已核对"}
    data[field] = value
    with pytest.raises(ValidationError):
        ReviewInput.model_validate(data)


@pytest.mark.parametrize("error,expected", [(None, Decision.APPROVE), (ErrorType.EXPIRED, Decision.REJECT)])
def test_auto_decisions_do_not_pause(tmp_path: Path, error: ErrorType | None, expected: Decision) -> None:
    claim, label, _ = sample(error)
    result = service(tmp_path, label.invoice).submit(claim, Path("unused.pdf"))
    assert result.status == "done"
    assert result.report.decision == expected
    assert result.report.review is None


def test_restart_and_duplicate_after_approval(tmp_path: Path) -> None:
    claim, label, _ = sample(ErrorType.CATEGORY_MISMATCH)
    pending = service(tmp_path, label.invoice).submit(claim, Path("unused.pdf"))
    restarted = service(tmp_path, label.invoice)
    done = restarted.review(pending.audit_id, ReviewInput(decision="approve", reviewer="张三", comment="属实"))
    assert done.report.decision == Decision.APPROVE
    duplicate = restarted.submit(claim, Path("unused.pdf"))
    assert duplicate.report.decision == Decision.REJECT
    assert "P02" in duplicate.report.cited_policies


def test_two_pending_invoices_cannot_both_be_approved(tmp_path: Path) -> None:
    claim, label, _ = sample(ErrorType.CATEGORY_MISMATCH)
    audit = service(tmp_path, label.invoice)
    first = audit.submit(claim, Path("unused.pdf"))
    second_claim = claim.model_copy(update={"claim_id": "C0002"})
    second = audit.submit(second_claim, Path("unused.pdf"))
    assert first.status == second.status == "pending_review"

    approve = ReviewInput(decision="approve", reviewer="财务", comment="核对通过")
    assert audit.review(first.audit_id, approve).report.decision == Decision.APPROVE
    with pytest.raises(ValueError, match=f"发票 {claim.invoice_no} 已在报销单 {claim.claim_id} 通过，不能重复通过"):
        audit.review(second.audit_id, approve)
    assert audit.get(second.audit_id).status == "pending_review"
    assert audit.get(second.audit_id).pending is not None

    reject = ReviewInput(decision="reject", reviewer="财务", comment="重复报销")
    assert audit.review(second.audit_id, reject).report.decision == Decision.REJECT


def test_extraction_failure_pauses(tmp_path: Path) -> None:
    claim, label, _ = sample()
    client = FakeClient(label.invoice)
    client.invoice_error = RuntimeError("离线抽取失败")
    audit = AuditService(client, tmp_path / "audit.db", tmp_path / "history.json")
    pending = audit.submit(claim, Path("unused.pdf"))
    assert pending.status == "pending_review"
    assert pending.pending.extraction.invoice is None
    assert pending.pending.baseline_decision is None
    done = audit.review(pending.audit_id, ReviewInput(decision="reject", reviewer="财务", comment="无法核验"))
    assert done.report.decision == Decision.REJECT
    assert done.report.needs_review is True


def test_list_audits_by_employee(tmp_path: Path) -> None:
    claim, label, _ = sample(ErrorType.CATEGORY_MISMATCH)
    audit = service(tmp_path, label.invoice)
    first = audit.submit(claim, Path("unused.pdf"))
    other = claim.model_copy(update={"claim_id": "C0002", "employee": "另一员工"})
    audit.submit(other, Path("unused.pdf"))

    assert [row.audit_id for row in audit.list_audits(employee=claim.employee)] == [first.audit_id]
    assert [row.audit_id for row in audit.list_audits("pending_review", claim.employee)] == [first.audit_id]
    assert audit.list_audits("done", claim.employee) == []
    assert first.employee == claim.employee


def test_employee_cannot_review_own_claim(tmp_path: Path) -> None:
    claim, label, _ = sample(ErrorType.CATEGORY_MISMATCH)
    audit = service(tmp_path, label.invoice)
    pending = audit.submit(claim, Path("unused.pdf"))
    own_review = ReviewInput(decision="approve", reviewer=claim.employee, comment="确认")

    with pytest.raises(ValueError, match="^不能复核自己提交的报销单$"):
        audit.review(pending.audit_id, own_review)
    assert audit.get(pending.audit_id).status == "pending_review"

    audit.review(pending.audit_id, ReviewInput(decision="reject", reviewer="王芳", comment="驳回"))
    with pytest.raises(ValueError, match="^不能复核自己提交的报销单$"):
        audit.review(pending.audit_id, own_review)


def test_old_audits_table_adds_employee(tmp_path: Path) -> None:
    db_path = tmp_path / "audit.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("""CREATE TABLE audits (
            audit_id TEXT PRIMARY KEY, claim_id TEXT NOT NULL, invoice_no TEXT NOT NULL,
            status TEXT NOT NULL, final_decision TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
    claim, label, _ = sample(ErrorType.CATEGORY_MISMATCH)
    audit = service(tmp_path, label.invoice)
    assert "employee" in {row["name"] for row in audit.conn.execute("PRAGMA table_info(audits)")}
    assert audit.submit(claim, Path("unused.pdf")).employee == claim.employee


def test_pause_requires_checkpointer() -> None:
    claim, label, _ = sample()
    with pytest.raises(ValueError):
        build_graph(FakeClient(label.invoice), pause_for_review=True)
