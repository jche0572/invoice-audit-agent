"""P14 关键字段交叉核对发现。

两路结果不一致或第二次读取失败时转人工，不能据此自动通过。
"""

from app.extraction.crosscheck import CrosscheckResult
from app.schemas import Decision, Finding


# ---------- 交叉核对 ----------


def check_crosscheck(result: CrosscheckResult) -> list[Finding]:
    """把字段分歧转为业务可读的人工复核原因。"""
    names = {"invoice_no": "发票号码", "total_amount": "价税合计"}
    places = {"text_rule": "文本", "invoice_no_large": "大号", "invoice_no_small": "小号",
              "total_amount_lowercase": "小写", "total_amount_uppercase": "大写",
              "uppercase_converted": "大写换算"}
    findings = []
    for field, item in result.fields.items():
        if item.consistent is not False and not item.cannot_verify:
            continue
        values = "，".join(f"{places[name]} {value}" for name, value in item.second.items() if value != "")
        detail = f"首次 {item.first}" + (f"，{values}" if values else "")
        status = "多处读取结果不一致" if item.consistent is False else "无法完成核对"
        message = f"{names[field]}{status}：{detail}，请对照原件核对"
        findings.append(Finding(policy="P14", decision=Decision.HUMAN_REVIEW, message=message))
    return findings
