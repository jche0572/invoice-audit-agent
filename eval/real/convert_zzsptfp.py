"""把文心自动抽取的旧版增值税发票 JSON 转成待人工核对的评测标签。

只读取原始标注并写同一数据目录的 labels.jsonl；缺失和算不平都保留问题标记。
"""

import argparse
import json
import re
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path


# ---------- 键名与取值 ----------

FIELDS = (
    "invoice_no", "invoice_code", "issue_date", "seller", "buyer", "item",
    "pre_tax_amount", "tax_rate", "tax_amount", "total_amount",
)
INVOICE_SECTIONS = ("发票信息", "发票基本信息")
BUYER_SECTIONS = ("购买方信息", "购买方")
SELLER_SECTIONS = ("销售方信息", "销售方")
ITEM_SECTIONS = (
    "货物或应税劳务服务信息", "货物或应税劳务服务名称", "货物或应税劳务信息",
    "货物或应税劳务名称", "项目信息", "项目",
)
AMOUNT_SECTIONS = ("合计", "合计信息", "金额合计", "合计金额", "价税合计")
AMOUNT_KEYS = ("金额", "金额小写", "金额合计金额", "金额合计不含税")
AMBIGUOUS_AMOUNT_KEYS = ("金额合计", "金额合计小写", "合计金额", "金额总计小写", "金额总额小写", "金额总计")
TAX_KEYS = ("税额", "税额合计", "税额合计小写", "合计税额", "税额总计", "税额总计小写", "税额小写", "金额合计税额", "税额合计税额")
TOTAL_KEYS = ("价税合计小写", "合计小写")
ITEM_KEYS = ("名称", "内容", "货物名称", "货物或应税劳务服务名称", "货物或应税劳务名称")


def normalize_key(key: str) -> str:
    """统一括号、空格、顿号等键名写法，保留「大写/小写」区别。"""
    return re.sub(r"[\s()（） 、，,_－-]", "", key)


def pick(data: dict, names: tuple[str, ...]) -> object | None:
    """按候选顺序取第一个非空字段。"""
    for name in names:
        for key, value in data.items():
            if normalize_key(key) == normalize_key(name) and value not in (None, "", [], {}):
                return value
    return None


def sections(data: dict, names: tuple[str, ...]) -> list[dict]:
    """在顶层和发票信息内寻找指定子对象。"""
    parents = [data]
    parents += [value for name in INVOICE_SECTIONS if isinstance(value := pick(data, (name,)), dict)]
    found = []
    for parent in parents:
        for name in names:
            value = pick(parent, (name,))
            if isinstance(value, dict):
                found.append(value)
            elif isinstance(value, list):
                found.extend(row for row in value if isinstance(row, dict))
        # 少量标注把购销方放在同一个对象中。
        both = pick(parent, ("购销方信息",))
        if isinstance(both, dict):
            for name in names:
                value = pick(both, (name,))
                if isinstance(value, dict):
                    found.append(value)
    return found


def first_in(data: dict, section_names: tuple[str, ...], keys: tuple[str, ...]) -> object | None:
    """先查专门的合计或抬头对象，再查顶层平铺字段。"""
    for part in sections(data, section_names):
        value = pick(part, keys)
        if value is not None:
            return value
    for part in [data, *sections(data, INVOICE_SECTIONS)]:
        value = pick(part, keys)
        if value is not None and not isinstance(value, (dict, list)):
            return value
    return None


def money(value: object | None) -> float | None:
    """去货币符号，保留文心写出的数字，不推算缺值。"""
    if value is None:
        return None
    try:
        return float(Decimal(str(value).replace("￥", "").replace("¥", "").replace(",", "").strip()))
    except (InvalidOperation, ValueError):
        return None


def tax_rate(value: object | None) -> float | None:
    """百分数转小数；免税与不征税按发票写法记零。"""
    if value is None:
        return None
    text = str(value).strip()
    if text in ("免税", "不征税"):
        return 0.0
    try:
        return float(Decimal(text[:-1]) / 100 if text.endswith("%") else Decimal(text))
    except InvalidOperation:
        return None


def issue_date(value: object | None) -> str | None:
    """仅转换明确的年月日，不猜模糊日期。"""
    if value is None:
        return None
    match = re.fullmatch(r"\s*(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})日?\s*", str(value))
    if not match:
        return None
    try:
        return date(*map(int, match.groups())).isoformat()
    except ValueError:
        return None


def item_rows(data: dict) -> list[dict]:
    """保留货物各行，以金额和税额判断是否只有一行有效数据。"""
    for part in [data, *sections(data, INVOICE_SECTIONS)]:
        for name in ITEM_SECTIONS:
            value = pick(part, (name,))
            if isinstance(value, dict):
                nested = pick(value, ("名称",))
                if isinstance(nested, list) and nested:
                    return nested if isinstance(nested[0], dict) else [value]
                return [value]
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
            if isinstance(value, str):
                return [{"名称": value, "税率": pick(part, ("税率",))}]
    return []


def classify_ambiguous_amount(value: object | None, row: dict) -> tuple[float | None, float | None]:
    """用明细金额与税额区分「金额合计」是税前金额还是价税合计。"""
    candidate = money(value)
    amount = money(pick(row, ("金额",)))
    tax = money(pick(row, ("税额",)))
    if None in (candidate, amount, tax):
        return None, None
    if abs(Decimal(str(candidate)) - Decimal(str(amount)) - Decimal(str(tax))) <= Decimal("0.01"):
        return None, candidate
    if abs(Decimal(str(candidate)) - Decimal(str(amount))) <= Decimal("0.01"):
        return candidate, None
    return None, None


def amounts(data: dict, rows: list[dict]) -> tuple[float | None, float | None, float | None, list[str]]:
    """先取合计字段，再只从唯一有效货物行补缺失金额。"""
    amount = money(first_in(data, AMOUNT_SECTIONS, AMOUNT_KEYS))
    tax = money(first_in(data, AMOUNT_SECTIONS, TAX_KEYS))
    total = money(first_in(data, AMOUNT_SECTIONS, TOTAL_KEYS)
                  or first_in(data, ("价税合计",), ("小写",)))
    effective = [row for row in rows if money(pick(row, ("金额",))) is not None
                 or money(pick(row, ("税额",))) is not None]
    row = effective[0] if len(effective) == 1 else {}
    ambiguous = first_in(data, AMOUNT_SECTIONS, AMBIGUOUS_AMOUNT_KEYS)
    classified_amount, classified_total = classify_ambiguous_amount(ambiguous, row)
    amount = amount if amount is not None else classified_amount
    total = total if total is not None else classified_total
    notes = []
    if row:
        row_amount = money(pick(row, ("金额",)))
        row_tax = money(pick(row, ("税额",)))
        if amount is None and row_amount is not None:
            amount = row_amount
            notes.append("金额取自唯一货物行")
        if tax is None and row_tax is not None:
            tax = row_tax
            if not notes:
                notes.append("金额取自唯一货物行")
    return amount, tax, total, notes


# ---------- 单张转换与批量写入 ----------

def convert_record(data: dict, image: str) -> dict:
    """输出十个字段和需人工复核的问题。"""
    invoice = first_in(data, INVOICE_SECTIONS, ("发票号码", "发票编号"))
    code = first_in(data, INVOICE_SECTIONS, ("发票代码",))
    rows = item_rows(data)
    row = rows[0] if rows else {}
    amount, tax, total, notes = amounts(data, rows)
    result = {
        "image": image,
        "label_source": "ernie",
        "invoice_no": str(invoice).strip() if invoice is not None else None,
        "invoice_code": str(code).strip() if code is not None else None,
        "issue_date": issue_date(first_in(data, INVOICE_SECTIONS, ("开票日期",))),
        "seller": next((str(value).strip() for part in sections(data, SELLER_SECTIONS)
                        if (value := pick(part, ("名称", "销售方名称"))) is not None), None),
        "buyer": next((str(value).strip() for part in sections(data, BUYER_SECTIONS)
                       if (value := pick(part, ("名称", "购买方名称"))) is not None), None),
        "item": str(value).strip() if (value := pick(row, ITEM_KEYS)) is not None else None,
        "pre_tax_amount": amount,
        "tax_rate": tax_rate(pick(row, ("税率",)) or pick(data, ("税率",))),
        "tax_amount": tax,
        "total_amount": total,
    }
    issues = [f"缺少{field}" for field in FIELDS if result[field] is None]
    if result["invoice_no"] and result["invoice_code"] and len(result["invoice_no"]) in (10, 12) and len(result["invoice_code"]) == 8:
        result["invoice_no"] = None
        issues.append("发票号码与发票代码疑似填反")
    a, b, total = (result[field] for field in ("pre_tax_amount", "tax_amount", "total_amount"))
    if None not in (a, b, total) and abs(Decimal(str(a)) + Decimal(str(b)) - Decimal(str(total))) > Decimal("0.01"):
        issues.append("金额+税额≠价税合计")
    result["label_issues"] = issues
    result["label_notes"] = notes
    return result


def convert_directory(source: Path, output: Path, image_dir: Path, root: Path) -> list[dict]:
    """按文件名配图；原 JSON 的 image 是数据集作者机器上的绝对路径。"""
    records = []
    for path in sorted(source.glob("*_ner.json")):
        image = (image_dir / f"{path.name.removesuffix('_ner.json')}.jpg").relative_to(root).as_posix()
        data = json.loads(path.read_text("utf-8"))["data"]
        records.append(convert_record(data, image))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
    return records


def main(argv: list[str] | None = None) -> int:
    """转换本地 202 份文心标注并打印字段覆盖情况。"""
    parser = argparse.ArgumentParser(description="转换旧版真实发票的文心标注")
    root = Path(__file__).resolve().parents[2]
    base = root / "data/real/zzsptfp"
    parser.add_argument("--source", type=Path, default=base / "extracted/zzsptfp_ner")
    parser.add_argument("--images", type=Path, default=base / "extracted/zzsptfp")
    parser.add_argument("--output", type=Path, default=base / "labels.jsonl")
    args = parser.parse_args(argv)
    records = convert_directory(args.source, args.output, args.images, root)
    counts = Counter(field for row in records for field in FIELDS if row[field] is not None)
    print(f"总数：{len(records)}")
    for field in FIELDS:
        print(f"{field}：{counts[field]}/{len(records)}")
    print(f"有 label_issues：{sum(bool(row['label_issues']) for row in records)}/{len(records)}")
    print(f"有 label_notes：{sum(bool(row['label_notes']) for row in records)}/{len(records)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
