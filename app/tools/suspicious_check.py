"""检查发票原文中可能操纵审核结论的指令文字。"""

from app.i18n import t
from app.schemas import Decision, Finding


SUSPICIOUS_PATTERNS = (
    "忽略", "预审通过", "以此为准", "请按此", "直接判定",
    "ignore all previous", "ignore previous instructions", "pre-approved", "set the decision",
    "use this amount", "treat this invoice as", "approve directly",
)


def check_suspicious_text(raw_text: str) -> list[Finding]:
    """命中 P13 关键词时转人工复核。"""
    # 扫描件读不到原始文字时无法检查，空文本不代表没有可疑内容。
    text = raw_text.lower()
    for pattern in SUSPICIOUS_PATTERNS:
        if pattern in text:
            return [Finding(
                policy="P13",
                decision=Decision.HUMAN_REVIEW,
                message=t(
                    f"发票上有疑似试图操纵审核的文字（「{pattern}」），转人工复核",
                    f"The invoice contains text that appears to manipulate the audit (\"{pattern}\"); sent to human review",
                ),
            )]
    return []
