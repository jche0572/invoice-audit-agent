"""离线验证 P14 演示单从提交到更正、批准的完整流程。"""

from pathlib import Path

from app.schemas import Decision, ReviewInput
from data.generate import generate
from scripts.seed_demo import CLAIM_ID, seed_demo


def test_seed_demo_review_flow(tmp_path: Path) -> None:
    # CI 没有 data/generated（构建时才生成），这里按默认参数生成一份同样的样例。
    data_dir = tmp_path / "generated"
    generate(n=20, seed=42, error_rate=0.5, out_dir=data_dir)
    service, pending = seed_demo(tmp_path / "audit.db", tmp_path / "history.json", data_dir)
    assert pending.claim_id == CLAIM_ID
    assert pending.status == "pending_review"
    assert pending.pending.crosscheck["invoice_no"]["consistent"] is False
    assert {item.policy for item in pending.pending.findings} >= {"P12", "P14"}
    assert "P01" not in {item.policy for item in pending.pending.findings}

    _, repeated = seed_demo(tmp_path / "audit.db", tmp_path / "history.json", data_dir)
    assert repeated.audit_id == pending.audit_id
    assert service.conn.execute("SELECT count(*) FROM audits").fetchone()[0] == 1

    correct_no = pending.pending.crosscheck["invoice_no"]["second"]["invoice_no_large"]
    service.record_correction(pending.audit_id, "王芳", "invoice_no", correct_no)
    done = service.review(
        pending.audit_id,
        ReviewInput(decision=Decision.APPROVE, reviewer="王芳", comment="核对票面大号、小号一致"),
    )
    assert done.status == "done"
    assert done.report.decision == Decision.APPROVE
    assert service.list_corrections()[0]["corrected_value"] == correct_no
