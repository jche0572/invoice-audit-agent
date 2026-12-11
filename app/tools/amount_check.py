"""金额校验工具：检查 P03 报销金额和 P04 发票金额。

输入发票与报销单，返回 list[Finding]；没有金额问题就返回空列表。
"""

from decimal import Decimal

from app.policy_rules import rules_for
from app.i18n import money, t
from app.schemas import Claim, Decision, Finding, Invoice


# ---------- 金额校验 ----------


def check_amount(invoice: Invoice, claim: Claim) -> list[Finding]:
    """找出发票金额计算或报销金额不一致的问题。"""
    findings: list[Finding] = []
    # 从十进制文本计算，避免 0.01 被浮点误差误判为超限。
    pre_tax = Decimal(str(invoice.pre_tax_amount))
    tax = Decimal(str(invoice.tax_amount))
    total = Decimal(str(invoice.total_amount))
    tolerance = Decimal(str(rules_for(claim.submit_date).amount_tolerance))
    sum_diff = abs(pre_tax + tax - total)
    tax_diff = abs(pre_tax * Decimal(str(invoice.tax_rate)) - tax)
    if sum_diff > tolerance or tax_diff > tolerance:
        findings.append(
            Finding(
                policy="P04",
                decision=Decision.REJECT,
                message=t(
                    f"发票金额不符：价税合计差 {sum_diff:.2f} 元，税额差 {tax_diff:.2f} 元",
                    f"Invoice arithmetic is off: total differs by ${sum_diff:.2f}, GST differs by ${tax_diff:.2f}",
                ),
            )
        )

    claim_diff = abs(Decimal(str(claim.claim_amount)) - total)
    if claim_diff > tolerance:
        findings.append(
            Finding(
                policy="P03",
                decision=Decision.REJECT,
                message=t(
                    f"报销金额 {claim.claim_amount:.2f} 元与发票价税合计 {invoice.total_amount:.2f} 元不一致",
                    f"Claim amount {money(claim.claim_amount)} does not match invoice total {money(invoice.total_amount)}",
                ),
            )
        )
    return findings
