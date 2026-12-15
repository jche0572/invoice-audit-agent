"""发票字段抽取入口：PDF 先读文本，图片直接交给 LLM 填写 Invoice。

输入 PDF 或图片路径和 LLMClient，返回 ExtractionResult；字段校验失败只重试一次。
"""

from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError

from app.extraction.cache import ExtractionCache
from app.extraction.pdf_text import read_pdf_text
from app.i18n import IS_EN, t
from app.llm import LLMClient, error_status
from app.schemas import ExtractionResult, Invoice


# ---------- 抽取要求 ----------

MAX_ATTEMPTS = 2
BUSY_MESSAGE = t("识别服务繁忙，请稍后点击重新识别；也可以直接提交，由复核员核对。",
                 "The invoice reader is busy. Try again shortly, or submit now and a reviewer will check it.")
UNAVAILABLE_MESSAGE = t("识别服务暂不可用，可继续手动填写提交，由复核员核对。",
                        "The invoice reader is unavailable. You can fill in the fields yourself and submit; a reviewer will check them.")
UNREADABLE_MESSAGE = t("部分字段无法从图片中读出，请确认照片清晰完整，或手动填写后提交。",
                       "Some fields couldn't be read. Check the photo is clear and complete, or fill them in yourself and submit.")


def failure_message(result: ExtractionResult) -> tuple[str, str]:
    """把抽取故障映射为用户可见的类别和业务提示。"""
    if result.failure == "call":
        if result.status_code in {500, 502, 503, 504}:
            return "busy", BUSY_MESSAGE
        return "unavailable", UNAVAILABLE_MESSAGE
    return "unreadable", UNREADABLE_MESSAGE


PROMPTS = {"v1": """请从发票中提取 Invoice 的九个字段，返回 JSON。
开票日期统一写成 YYYY-MM-DD。
金额只写数字，不带 ¥ 符号或千分位逗号。
税率写成小数：6% 写 0.06，「不征税」写 0。
发票号码原样保留 20 位，必须当字符串处理，不能丢掉前导 0。
只照抄发票所写的内容，不计算、不修正任何金额或字段错误。
发票本身算不平正是后续 P04 要查的问题，不能替发票改对。"""}
PROMPTS["v2"] = PROMPTS["v1"] + """
金额以阿拉伯数字为准，忽略旁边的中文大写金额；去掉 ¥ 和千分位逗号。
把 2026年10月01日 等中文日期写成 YYYY-MM-DD。
税率「免税」和「不征税」都写成 0。
若 PDF 只有扫描图片，请仔细读取图像中的每个字段，尤其是发票号码。"""
PROMPTS["v3"] = PROMPTS["v2"] + """
旧版增值税发票的 invoice_no 只填「发票号码」（通常为 8 位），不要填「发票代码」或「机打号码」。
有多行货物时，item 填第一行货物名称，pre_tax_amount 和 tax_amount 填「合计」行的金额和税额，tax_rate 填第一行税率。
buyer 和 seller 分别填购买方、销售方的名称。"""
PROMPTS["v4"] = """请从发票中提取 Invoice 的九个字段，返回 JSON。
格式：issue_date 写成 YYYY-MM-DD，包括「2026年10月01日」等中文日期。金额只写阿拉伯数字，去掉 ¥ 和千分位逗号；以阿拉伯数字为准，忽略中文大写金额。tax_rate 写小数，6% 写 0.06，「免税」「不征税」写 0。
发票号码：全电发票（数电票）的 invoice_no 填 20 位发票号码；旧版增值税发票填票面右上角「No」后的发票号码（通常 8 位），不要填「发票代码」（通常 10 或 12 位）或「机打号码」。号码一律作为字符串，保留前导 0，逐位照抄。
多行货物：item 填第一行货物或服务名称；pre_tax_amount 和 tax_amount 填「合计」行的金额与税额，含折扣行时使用已扣除折扣的合计；tax_rate 填第一行税率；total_amount 填价税合计（小写）。
双方名称：buyer 填购买方名称，seller 填销售方名称，不要填反。
照抄原则：只照抄发票所写内容，不计算、不修正任何金额或字段错误。发票本身算不平正是后续 P04 要查的问题，不能替发票改对。
扫描件或照片：逐字读取图像，尤其是号码和金额。"""

if IS_EN:
    # 英文版发票：澳元、GST，以及英文日期。
    PROMPTS = {"v1": """Extract the nine Invoice fields from this invoice and return JSON.
Write the invoice date as YYYY-MM-DD.
Write amounts as plain numbers, without $ signs or thousands separators.
Write the GST rate as a decimal: 10% is 0.1, and "GST-free" is 0.
Copy the 20-digit invoice number exactly, as a string, keeping any leading zeros.
Only copy what the invoice says; do not calculate or correct any amount or field.
An invoice that does not add up is exactly what the later P04 check looks for, so never fix it."""}
    PROMPTS["v2"] = PROMPTS["v1"] + """
Use the numeric amounts and ignore any amount written out in words; drop $ signs and commas.
Convert dates such as 1 October 2026 to YYYY-MM-DD.
If the PDF is only a scanned image, read every field in the image carefully, especially the invoice number."""
    # 英文发票只有一种版式；v3、v4 沿用 v2，保证各版本号在英文版都可用。
    PROMPTS["v3"] = PROMPTS["v2"]
    PROMPTS["v4"] = PROMPTS["v2"]

EXTRACTION_PROMPT = PROMPTS["v1"]


# ---------- 字段抽取 ----------


def extract_invoice(pdf_path: Path, client: LLMClient, prompt_version: str = "v1",
                    cache: ExtractionCache | None = None) -> ExtractionResult:
    """从发票 PDF 或图片提取并校验字段，失败时返回原因。"""
    if cache is not None and not pdf_path.exists():
        cache = None
    if cache is not None:
        key = (
            sha256(pdf_path.read_bytes()).hexdigest(),
            getattr(client, "cache_model", getattr(client, "model", "unknown")),
            prompt_version,
            sha256(PROMPTS[prompt_version].encode("utf-8")).hexdigest(),
        )
        hit = cache.get(*key)
        if hit is not None:
            return hit.model_copy(update={"cached": True})
    mime_type = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}.get(pdf_path.suffix.lower())
    raw_text = "" if mime_type else read_pdf_text(pdf_path)
    source = "image" if mime_type else ("text" if raw_text else "pdf")
    pdf_bytes = None if raw_text else pdf_path.read_bytes()
    if raw_text:
        prompt = PROMPTS[prompt_version] + t(f"\n\n发票文本：\n{raw_text}", f"\n\nInvoice text:\n{raw_text}")
    elif mime_type:
        prompt = PROMPTS[prompt_version] + t("\n\n请读取附带的发票图片。", "\n\nRead the attached invoice image.")
    else:
        prompt = PROMPTS[prompt_version] + t("\n\n请读取附带的 PDF 发票。", "\n\nRead the attached PDF invoice.")
    error: str | None = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            if mime_type:
                response = client.generate_json(prompt, Invoice, pdf_bytes=pdf_bytes, mime_type=mime_type)
            else:
                response = client.generate_json(prompt, Invoice, pdf_bytes=pdf_bytes)
        # SDK 的网络、额度、配置等异常类型各异，统一转成抽取失败结果。
        except Exception as exc:
            # 这类调用故障重试一次通常无用；只对字段校验失败重试。
            return ExtractionResult(
                invoice=None,
                source=source,
                raw_text=raw_text,
                error=t("模型调用失败：", "Model call failed: ") + f"{type(exc).__name__}: {exc}",
                attempts=attempt,
                failure="call",
                status_code=error_status(exc),
            )
        try:
            invoice = Invoice.model_validate_json(response)
            result = ExtractionResult(
                invoice=invoice,
                source=source,
                raw_text=raw_text,
                error=None,
                attempts=attempt,
                failure=None,
                status_code=None,
            )
            if cache is not None:
                cache.put(*key, result)
            return result
        except ValidationError as exc:
            error = str(exc)
            # 只反馈字段校验错误；模型不能据此计算或修正发票原有金额。
            prompt += t(f"\n\n上次输出未通过字段校验：\n{error}\n请按原发票内容重新输出。",
                        f"\n\nThe previous output failed field validation:\n{error}\nOutput again from the original invoice.")

    return ExtractionResult(
        invoice=None,
        source=source,
        raw_text=raw_text,
        error=error,
        attempts=MAX_ATTEMPTS,
        failure="validation",
        status_code=None,
    )
