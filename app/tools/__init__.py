"""汇总四个纯 Python 工具：金额校验、查重、规则检查和制度检索。

前三个工具接收发票、报销单或历史记录，合并返回 list[Finding]；无问题为空列表。
制度检索按编号提供原文；结论按驳回 > 转人工 > 通过，因为硬性违规不能被复核建议覆盖。
"""

from app.schemas import Claim, Decision, Finding, Invoice
from app.tools.amount_check import check_amount
from app.tools.duplicate_check import check_duplicate
from app.tools.rule_check import check_invoice_no, check_rules


# ---------- 汇总检查 ----------


def run_all_checks(invoice: Invoice, claim: Claim, history: dict[str, str]) -> list[Finding]:
    """依次执行金额校验、查重和制度规则检查。"""
    return (
        check_amount(invoice, claim)
        + check_duplicate(invoice, history)
        + check_rules(invoice, claim)
        + check_invoice_no(invoice, claim)
    )


def suggest_decision(findings: list[Finding]) -> Decision:
    """给出纯规则基线结论，供阶段 4 的 LLM 写理由、做最终判断，阶段 6 也可用于评测。"""
    if any(finding.decision == Decision.REJECT for finding in findings):
        return Decision.REJECT
    if any(finding.decision == Decision.HUMAN_REVIEW for finding in findings):
        return Decision.HUMAN_REVIEW
    return Decision.APPROVE
