"""查重工具：检查 P02 同一发票是否已报销。

输入发票与已报销记录，返回 list[Finding]；没有重复就返回空列表。
"""

import json
from pathlib import Path

from app.i18n import t
from app.schemas import Decision, Finding, Invoice


# ---------- 历史记录 ----------


def load_history(path: Path) -> dict[str, str]:
    """读取已报销发票号及其原报销单号。"""
    records = json.loads(path.read_text(encoding="utf-8"))
    return {record["invoice_no"]: record["claim_id"] for record in records}


# ---------- 查重 ----------


def check_duplicate(invoice: Invoice, history: dict[str, str]) -> list[Finding]:
    """查找当前发票是否已经报销过。"""
    if invoice.invoice_no not in history:
        return []
    return [
        Finding(
            policy="P02",
            decision=Decision.REJECT,
            message=t(
                f"发票 {invoice.invoice_no} 已由报销单 {history[invoice.invoice_no]} 报销",
                f"Invoice {invoice.invoice_no} was already reimbursed on claim {history[invoice.invoice_no]}",
            ),
        )
    ]
