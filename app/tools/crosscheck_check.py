"""P14 关键字段交叉核对发现。

两路结果不一致或第二次读取失败时转人工，不能据此自动通过。
"""

from app.extraction.crosscheck import CrosscheckResult
from app.i18n import t
from app.schemas import Decision, Finding


# ---------- 交叉核对 ----------


def check_crosscheck(result: CrosscheckResult) -> list[Finding]:
    """把字段分歧转为业务可读的人工复核原因。"""
    names = {"invoice_no": t("发票号码", "Invoice number"), "total_amount": t("价税合计", "Total incl. GST")}
    places = {"text_rule": t("文本", "text"), "invoice_no_large": t("大号", "second read"),
              "invoice_no_small": t("小号", "small print"),
              "total_amount_lowercase": t("小写", "second read"), "total_amount_uppercase": t("大写", "in words"),
              "uppercase_converted": t("大写换算", "words converted")}
    findings = []
    for field, item in result.fields.items():
        if item.consistent is not False and not item.cannot_verify:
            continue
        values = t("，", ", ").join(f"{places[name]} {value}" for name, value in item.second.items() if value != "")
        detail = t("首次 ", "first read ") + f"{item.first}" + (t("，", ", ") + values if values else "")
        status = (t("多处读取结果不一致", " readings don't match") if item.consistent is False
                  else t("无法完成核对", " could not be verified"))
        message = names[field] + status + t("：", ": ") + detail + t("，请对照原件核对", "; check against the original")
        findings.append(Finding(policy="P14", decision=Decision.HUMAN_REVIEW, message=message))
    return findings
