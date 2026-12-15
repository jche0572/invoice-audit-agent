"""关键字段交叉核对：文本走规则，图片读取不同印刷位置与金额写法。

模型只誊写第二路内容；代码转换大写金额、比较字段并标出疑点。
"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pydantic import BaseModel

from app.i18n import IS_EN
from app.llm import LLMClient
from app.schemas import ExtractionResult


# ---------- 第二路誊写 ----------


class KeyFields(BaseModel):
    """分别誊写两处号码与两种金额，不能让模型合并或计算。"""

    invoice_no_large: str
    invoice_no_small: str = ""
    total_amount_lowercase: str
    total_amount_uppercase: str


SECOND_READ_PROMPT = """请只从发票原图誊写以下四处内容，逐位核对，返回 JSON；不要参考或推断其他字段。
invoice_no_large：右上角大字 No/№ 后面的发票号码；全电发票则是页面上单独印出的 20 位发票号码。只写数字，不要抄发票代码。
invoice_no_small：旧版增值税发票右侧小字「发票代码 / 发票号码」中的斜杠后号码，只写数字，不要抄斜杠前的代码。全电发票没有第二处号码时写空字符串。
total_amount_lowercase：「（小写）」后的阿拉伯数字金额，原样誊写，不计算。
total_amount_uppercase：「（大写）」后的中文大写金额，连同圆/元、角、分、整原样誊写；不要换算成数字。
两处号码或两种金额即使看起来不同，也分别照抄；看不清时留空，不猜。"""

if IS_EN:
    # 英文版（澳洲）发票只有一处发票号码，也没有中文大写金额：只独立再读号码和含 GST 总额。
    SECOND_READ_PROMPT = """Transcribe only the following from the invoice image, digit by digit, and return JSON. Do not use or infer any other field.
invoice_no_large: the invoice number exactly as printed. Digits only.
invoice_no_small: always an empty string.
total_amount_lowercase: the total including GST, in figures, exactly as printed. Do not calculate it.
total_amount_uppercase: always an empty string.
If something is unclear, leave it empty; do not guess."""


@dataclass
class FieldComparison:
    """首次值、各独立读数与逐路径核对结果。"""

    first: str | float
    second: dict[str, str | float]
    checks: dict[str, bool | None]
    consistent: bool | None
    source: str
    cannot_verify: bool = False


@dataclass
class CrosscheckResult:
    """两项关键字段的交叉核对结果。"""

    fields: dict[str, FieldComparison]


# ---------- 大写金额换算 ----------


DIGITS = {"零": 0, "壹": 1, "贰": 2, "叁": 3, "肆": 4, "伍": 5,
          "陆": 6, "柒": 7, "捌": 8, "玖": 9, "参": 3}
SMALL_UNITS = {"拾": 10, "佰": 100, "仟": 1000}
LARGE_UNITS = {"万": 10000, "亿": 100000000}


def uppercase_amount(text: str) -> Decimal | None:
    """将常见人民币大写金额换成元；无法明确解析时不猜。"""
    value = re.sub(r"\s", "", text).removeprefix("人民币")
    match = re.fullmatch(r"(.+?)[圆元](整|正|.*)", value)
    if match is None:
        return None
    whole, fraction = match.groups()
    total = section = 0
    digit = None
    for char in whole:
        if char in DIGITS:
            if digit not in (None, 0) and DIGITS[char] != 0:
                return None
            digit = DIGITS[char]
        elif char in SMALL_UNITS and digit is not None:
            section += digit * SMALL_UNITS[char]
            digit = None
        elif char in LARGE_UNITS:
            section += digit or 0
            total += section * LARGE_UNITS[char]
            section = 0
            digit = None
        else:
            return None
    total += section + (digit or 0)
    if fraction in ("整", "正", ""):
        return Decimal(total)
    cents = 0
    last_unit = 10
    # 模型和部分票面会把「叁」写作「参」，角分也按同一数值解析。
    for number, unit in re.findall(r"([零壹贰叁肆伍陆柒捌玖参])([角分])", fraction):
        rank = 1 if unit == "角" else 2
        if rank <= last_unit and last_unit != 10:
            return None
        cents += DIGITS[number] * (10 if unit == "角" else 1)
        last_unit = rank
    if re.fullmatch(r"(?:零?[零壹贰叁肆伍陆柒捌玖参][角分]){1,2}", fraction) is None:
        return None
    return Decimal(total) + Decimal(cents) / 100


def lowercase_amount(text: str) -> Decimal | None:
    """只解析小写数字金额，拒绝无法核实的文字。"""
    value = text.strip().removeprefix("AUD").removeprefix("A").strip().lstrip("¥￥$").replace(",", "").strip()
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", value):
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


# ---------- 文本规则 ----------


def text_fields(raw_text: str) -> dict[str, str | float]:
    """只读取标志明确的号码和小写金额，找不到时跳过。"""
    fields: dict[str, str | float] = {}
    number = re.search(r"(?<!\d)\d{20}(?!\d)", raw_text)
    if number is None:
        number = re.search(r"(?:No\.?|№)\s*[:：]?\s*(\d{8})(?!\d)", raw_text, re.I)
    if number is not None:
        fields["invoice_no"] = number.group(1) if number.lastindex else number.group()
    amount = re.search(r"[（(]小写[）)]\s*[:：]?\s*[¥￥]?\s*([\d,]+(?:\.\d{1,2})?)", raw_text)
    if amount is None and IS_EN:
        amount = re.search(r"(?:Total incl\.? GST|Amount due)\s*:?\s*(?:AUD|A?\$)\s*([\d,]+(?:\.\d{1,2})?)", raw_text, re.I)
    if amount is not None:
        fields["total_amount"] = float(amount.group(1).replace(",", ""))
    return fields


def _comparison(first: str | float, second: dict[str, str | float],
                checks: dict[str, bool | None], source: str, required: tuple[str, ...]) -> FieldComparison:
    """缺少必要读数时不判通过；任一路明确分歧都标不一致。"""
    missing = any(name not in second or second[name] in ("", None) for name in required)
    consistent = False if False in checks.values() else (None if missing else True)
    return FieldComparison(first, second, checks, consistent, source, missing)


def crosscheck(extraction: ExtractionResult, pdf_path: Path, client: LLMClient) -> CrosscheckResult:
    """文本走规则；图像分别核对印刷位置和大写金额。"""
    assert extraction.invoice is not None
    first = extraction.invoice
    if extraction.source == "text":
        values = text_fields(extraction.raw_text)
        fields = {}
        for name in ("invoice_no", "total_amount"):
            other = values.get(name)
            initial = getattr(first, name)
            same = None if other is None else (
                initial == other if name == "invoice_no"
                else abs(Decimal(str(initial)) - Decimal(str(other))) <= Decimal("0.01")
            )
            fields[name] = FieldComparison(initial, {"text_rule": other} if other is not None else {},
                                           {"text_rule": same}, same, "text_rule")
        return CrosscheckResult(fields)
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}.get(
        pdf_path.suffix.lower(), "application/pdf")
    try:
        raw = client.generate_json(SECOND_READ_PROMPT, KeyFields, pdf_bytes=pdf_path.read_bytes(), mime_type=mime)
        read = KeyFields.model_validate_json(raw)
    except Exception:
        read = KeyFields(invoice_no_large="", total_amount_lowercase="", total_amount_uppercase="")
    large = read.invoice_no_large.strip()
    small = read.invoice_no_small.strip()
    lower = lowercase_amount(read.total_amount_lowercase)
    upper = uppercase_amount(read.total_amount_uppercase)
    number_values = {"invoice_no_large": large, "invoice_no_small": small}
    amount_values = {"total_amount_lowercase": read.total_amount_lowercase.strip(),
                     "total_amount_uppercase": read.total_amount_uppercase.strip()}
    if upper is not None:
        amount_values["uppercase_converted"] = float(upper)
    number_checks = {
        "invoice_no_large": large == first.invoice_no if large else None,
        "invoice_no_small": small == first.invoice_no if small else None,
        "invoice_no_between_locations": large == small if large and small else None,
    }
    amount_checks = {
        "total_amount_lowercase": abs(lower - Decimal(str(first.total_amount))) <= Decimal("0.01") if lower is not None else None,
        "total_amount_uppercase": abs(upper - Decimal(str(first.total_amount))) <= Decimal("0.01") if upper is not None else None,
        "total_amount_between_forms": abs(lower - upper) <= Decimal("0.01") if lower is not None and upper is not None else None,
    }
    if IS_EN:
        # 英文发票没有第二处号码和大写金额：不展示这两项空读数。
        for values, checks, names in ((number_values, number_checks, ("invoice_no_small", "invoice_no_between_locations")),
                                      (amount_values, amount_checks, ("total_amount_uppercase", "total_amount_between_forms"))):
            for name in names:
                values.pop(name, None)
                checks.pop(name, None)
        number_required = ("invoice_no_large",)
        amount_required = ("total_amount_lowercase",)
    else:
        number_required = ("invoice_no_large", "invoice_no_small") if len(first.invoice_no) == 8 else ("invoice_no_large",)
        amount_required = ("total_amount_lowercase", "total_amount_uppercase", "uppercase_converted")
    fields = {
        "invoice_no": _comparison(first.invoice_no, number_values, number_checks, "second_read", number_required),
        "total_amount": _comparison(first.total_amount, amount_values, amount_checks, "second_read", amount_required),
    }
    return CrosscheckResult(fields)
