"""只用于本地演示 P14 复核流程；使用离线假客户端，不调用模型。"""

import json
from pathlib import Path
from unittest.mock import patch

from app.extraction.crosscheck import KeyFields
from app.i18n import IS_EN, t
from app.llm import TokenUsage
from app.schemas import AuditStatus, Claim, Invoice, Judgment
from app.service import AuditService
from data.generate import chinese_amount


ROOT = Path(__file__).resolve().parents[1]
CLAIM_ID = "DEMO-P14-C0008"


class DemoClient:
    """首次误读一位票号，二次读取按票面返回正确号码。"""

    model = "offline-demo-p14"
    last_usage = TokenUsage()

    def __init__(self, invoice: Invoice) -> None:
        self.invoice = invoice

    def generate_json(self, prompt, schema, pdf_bytes=None, mime_type="application/pdf"):
        if schema is Invoice:
            wrong = self.invoice.invoice_no.replace("6", "5", 1)
            if wrong == self.invoice.invoice_no:
                # 号码里没有 6 时改最后一位，保证首次读数一定有一位不同。
                wrong = wrong[:-1] + ("1" if wrong[-1] != "1" else "2")
            return self.invoice.model_copy(update={"invoice_no": wrong}).model_dump_json()
        if schema is KeyFields:
            return KeyFields(
                invoice_no_large=self.invoice.invoice_no,
                invoice_no_small="" if IS_EN else self.invoice.invoice_no,
                total_amount_lowercase=(f"${self.invoice.total_amount:,.2f}" if IS_EN
                                        else f"{self.invoice.total_amount:.2f}"),
                # 用生成器同一换算函数写大写金额，保证与票面一致、不受样例变化影响；英文发票没有大写金额。
                total_amount_uppercase="" if IS_EN else chinese_amount(self.invoice.total_amount),
            ).model_dump_json()
        if schema is Judgment:
            return Judgment(
                summary=t("票号两次读数不一致，需人工核对原件。",
                          "The two readings of the invoice number differ; check against the original."),
                reasons=[t("P12：报销单与首次识别票号不同", "P12: the claim's invoice number differs from the first read"),
                         t("P14：票面票号与首次识别不同", "P14: the printed invoice number differs from the first read")],
                escalate=False,
                escalate_reason=None,
            ).model_dump_json()
        raise AssertionError(schema)


def seed_demo(
    db_path: Path, history_path: Path, data_dir: Path = ROOT / "data/generated"
) -> tuple[AuditService, AuditStatus]:
    """提交一张近期样例；已有同编号记录时直接返回，保证重复运行不插入。"""
    claims = [json.loads(line) for line in (data_dir / "claims.jsonl").read_text().splitlines()]
    labels = [json.loads(line) for line in (data_dir / "labels.jsonl").read_text().splitlines()]
    claim_data = next(row for row in claims if row["claim_id"] == "C0008")
    invoice = Invoice.model_validate(next(row["invoice"] for row in labels if row["claim_id"] == "C0008"))
    claim = Claim.model_validate({**claim_data, "claim_id": CLAIM_ID})
    service = AuditService(DemoClient(invoice), db_path, history_path)
    existing = service.conn.execute("SELECT audit_id FROM audits WHERE claim_id = ?", (CLAIM_ID,)).fetchone()
    if existing is not None:
        return service, service.get(existing["audit_id"])

    # 样例 PDF 有文字层；演示时模拟扫描件，才能走 P14 的独立二次读取。
    with patch("app.extraction.extract.read_pdf_text", return_value=""):
        audit = service.submit(claim, data_dir / claim.invoice_file)
    if audit.status != "pending_review" or audit.pending.crosscheck["invoice_no"]["consistent"] is not False:
        raise RuntimeError("演示单据未进入 P14 人工复核")
    return service, audit


if __name__ == "__main__":
    service, audit = seed_demo(
        ROOT / "data/runtime/audit.db",
        ROOT / "data/generated/reimbursed_history.json",
    )
    print(f"{audit.claim_id}: {audit.status} ({audit.audit_id})")
