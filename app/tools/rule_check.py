"""规则检查工具：检查 P01、P05–P11 的日期、限额和项目类别。

输入发票与报销单，返回 list[Finding]；没有违反规则就返回空列表。
"""

import re

from app.i18n import category_label, money, money_limit, t
from app.policy_rules import rules_for
from app.schemas import Category, Claim, Decision, Finding, Invoice


# ---------- 项目识别 ----------


def tax_category(item: str) -> str | None:
    """提取星号中的税收分类，如 "*餐饮服务*餐费" → "餐饮服务"。"""
    # 只看项目名的税收分类；销售方叫「某某酒店」不能因此被当成酒类。
    match = re.search(r"\*([^*]+)\*", item)
    return match.group(1) if match else None


def item_category(item: str) -> Category | None:
    """根据税收分类判断发票项目的报销类别。"""
    category = tax_category(item)
    # 英文版发票同样用 *分类*项目 的写法，例如 "*Catering services*Meals"。
    if category in ("餐饮服务", "Catering services"):
        return Category.MEAL
    if category in ("住宿服务", "Accommodation services"):
        return Category.HOTEL
    if category in ("运输服务", "Transport services"):
        return Category.TRANSPORT
    if category in ("文具", "计算机外部设备", "Stationery", "Computer peripherals"):
        return Category.OFFICE
    return None


def is_non_reimbursable(item: str) -> bool:
    """判断发票项目是否属于制度规定的不予报销项目。"""
    return tax_category(item) in (
        "烟草制品", "酒", "预付卡销售", "Tobacco products", "Alcohol", "Prepaid cards",
    ) or any(
        word in item.lower()
        for word in ("购物卡", "礼品卡", "预付卡", "shopping card", "gift card", "prepaid card")
    )


# ---------- 制度检查 ----------


def check_rules(invoice: Invoice, claim: Claim) -> list[Finding]:
    """找出违反日期、费用标准及项目类别规则的问题。"""
    findings: list[Finding] = []
    # 按提交时执行的制度核对，后续版本不追溯旧报销单。
    rules = rules_for(claim.submit_date)
    days = (claim.submit_date - invoice.issue_date).days
    # 制度写的是「不得超过 90 天」，所以正好 90 天仍可通过。
    if days > rules.expiry_days:
        findings.append(
            Finding(
                policy="P01",
                decision=Decision.REJECT,
                message=t(
                    f"开票至提交相隔 {days} 天，超过 {rules.expiry_days} 天时限",
                    f"Submitted {days} days after the invoice date, beyond the {rules.expiry_days}-day limit",
                ),
            )
        )

    # P05–P08 按报销单填写的类别检查；发票类别不符由 P10 单独处理。
    # 一张报销单只填一个类别，因此这四条用 if/elif 互斥。
    if claim.category == Category.MEAL and claim.attendees:
        per_person = invoice.total_amount / claim.attendees
        if per_person > rules.meal_limit_per_person:
            findings.append(
                Finding(
                    policy="P05",
                    decision=Decision.REJECT,
                    message=t(
                        f"人均 {per_person:.2f} 元，超过 {rules.meal_limit_per_person:g} 元上限",
                        f"{money(per_person)} per person, above the {money_limit(rules.meal_limit_per_person)} limit",
                    ),
                )
            )
    elif claim.category == Category.HOTEL and claim.nights:
        per_night = invoice.total_amount / claim.nights
        limit = rules.hotel_limit.tier1 if claim.city in rules.tier1_cities else rules.hotel_limit.other
        if per_night > limit:
            findings.append(
                Finding(
                    policy="P06",
                    decision=Decision.REJECT,
                    message=t(
                        f"{claim.city}每晚 {per_night:.2f} 元，超过 {limit} 元上限",
                        f"{money(per_night)} per night in {claim.city}, above the {money_limit(limit)} limit",
                    ),
                )
            )
    elif claim.category == Category.TRANSPORT and invoice.total_amount > rules.transport_limit:
        # 超标交通费可附行程说明后报销，所以交人工复核而非直接驳回。
        findings.append(
            Finding(
                policy="P07",
                decision=Decision.HUMAN_REVIEW,
                message=t(
                    f"交通费 {invoice.total_amount:.2f} 元，超过 {rules.transport_limit:g} 元上限，需附行程说明",
                    f"Transport {money(invoice.total_amount)}, above the {money_limit(rules.transport_limit)} limit; a trip explanation is needed",
                ),
            )
        )
    elif claim.category == Category.OFFICE and invoice.total_amount > rules.office_limit:
        findings.append(
            Finding(
                policy="P08",
                decision=Decision.REJECT,
                message=t(
                    f"办公用品 {invoice.total_amount:.2f} 元，超过 {rules.office_limit:g} 元上限",
                    f"Office supplies {money(invoice.total_amount)}, above the {money_limit(rules.office_limit)} limit",
                ),
            )
        )

    if is_non_reimbursable(invoice.item):
        findings.append(
            Finding(
                policy="P09",
                decision=Decision.REJECT,
                message=t(
                    f"发票项目 {invoice.item} 属于不予报销项目",
                    f"Invoice item {invoice.item} is not reimbursable",
                ),
            )
        )
    else:
        # 烟酒、购物卡本就不属于报销类别；命中 P09 后再报 P10 只是重复。
        category = item_category(invoice.item)
        if category is not None and category != claim.category:
            findings.append(
                Finding(
                    policy="P10",
                    decision=Decision.HUMAN_REVIEW,
                    message=t(
                        f"发票项目属于{category.value}，报销单填写{claim.category.value}",
                        f"Invoice is for {category_label(category.value)}, but the claim says {category_label(claim.category.value)}",
                    ),
                )
            )

    # P11 说的是「单笔报销金额」，因此看报销单金额而非发票金额。
    if claim.claim_amount > rules.large_amount:
        findings.append(
            Finding(
                policy="P11",
                decision=Decision.HUMAN_REVIEW,
                message=t(
                    f"报销金额 {claim.claim_amount:.2f} 元，超过 {rules.large_amount:g} 元，需人工复核",
                    f"Claim of {money(claim.claim_amount)} is above {money_limit(rules.large_amount)} and needs human review",
                ),
            )
        )
    return findings


# ---------- 单据信息一致 ----------


def check_invoice_no(invoice: Invoice, claim: Claim) -> list[Finding]:
    """发票号与报销单不一致时，按 P12 转人工复核。"""
    # 阶段 3 以前发票号直接取自标准答案；现在由 LLM 读 PDF，必须核对两处号码。
    if claim.invoice_no == invoice.invoice_no:
        return []
    return [
        Finding(
            policy="P12",
            decision=Decision.HUMAN_REVIEW,
            message=t(
                f"报销单发票号 {claim.invoice_no} 与发票上的 {invoice.invoice_no} 不一致",
                f"Invoice number on the claim ({claim.invoice_no}) differs from the invoice ({invoice.invoice_no})",
            ),
        )
    ]
