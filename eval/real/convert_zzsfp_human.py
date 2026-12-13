"""把 PaddleOCR KIE 人工标注转成真实发票评测标签。

按 question 与 answer 的 linking 配对；设计上未标的字段留空，不记缺失问题。
"""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from eval.real.convert_zzsptfp import FIELDS, issue_date, money, tax_rate


# ---------- 问题词与答案 ----------

QUESTION_NAMES = {
    "invoice_no": ("no", "发票号码"),
    "issue_date": ("开票日期", "开叠日期", "开日期"),
    "buyer": ("名称",),
    "pre_tax_amount": ("金额", "金颈", "全领", "金镇"),
    "tax_rate": ("税率",),
    "tax_amount": ("税额", "税颜", "税领", "税颈"),
    "total_amount": ("价税合计",),
}
MARKED_FIELDS = tuple(QUESTION_NAMES)


def normalize_question(value: str) -> str:
    """去标点与空白，使冒号和 OCR 写法按候选词匹配。"""
    return re.sub(r"[\s:：、，,]", "", value).lower()


def question_field(value: str) -> str | None:
    """只接受已知问题词，不把地址、税号误当名称或金额。"""
    key = normalize_question(value)
    return next((field for field, names in QUESTION_NAMES.items() if key in names), None)


def human_money(raw: str) -> float | None:
    """解析人工标注的金额，修正 OCR 把符号认错的情况。

    这份标注的文字先由 OCR 识别：「￥」常被认成「手」「鄂」等字，
    小数点偶尔被认成「-」。只在剩下的部分是「数字.两位数字」时才接受，
    其余情况仍返回 None，不猜。
    """
    value = money(raw)
    if value is not None:
        return value
    match = re.fullmatch(r"\D?(\d+)[.\-](\d{2})", raw)
    return float(f"{match.group(1)}.{match.group(2)}") if match else None


def convert_annotations(annotations: list[dict], image: str) -> dict:
    """将一张图的问答连线转为字段；看不清或无法解析的答案不猜。"""
    by_id = {entry["id"]: entry for entry in annotations}
    result = {"image": image, "label_source": "human", **{field: None for field in FIELDS}}
    issues = []
    pairs = {tuple(pair) for entry in annotations for pair in entry.get("linking", [])}
    for question_id, answer_id in sorted(pairs):
        question = by_id[question_id]
        answer = by_id[answer_id]
        if question["label"] != "question" or answer["label"] != "answer":
            continue
        field = question_field(question["transcription"])
        if field is None:
            continue
        raw = answer["transcription"].strip()
        if "#" in raw:
            issues.append(f"{field} 答案含看不清的字")
            continue
        if field == "issue_date":
            value = issue_date(raw)
        elif field == "tax_rate":
            value = tax_rate(raw)
        elif field in ("pre_tax_amount", "tax_amount", "total_amount"):
            value = human_money(raw)
        else:
            value = raw or None
        if value is None:
            issues.append(f"{field} 答案无法解析")
        elif result[field] is not None and result[field] != value:
            issues.append(f"{field} 有不同的人工答案")
        else:
            result[field] = value
    issues.extend(f"缺少{field}的人工标注" for field in MARKED_FIELDS if result[field] is None and not any(field in issue for issue in issues))
    result["label_issues"] = issues
    return result


# ---------- 批量转换 ----------

def convert_files(files: list[Path], image_dir: Path, output: Path, root: Path) -> list[dict]:
    """读 train/val 的每行问答，图片保留在原数据目录。"""
    records = []
    for path in files:
        for line in path.read_text("utf-8").splitlines():
            name, payload = line.split("\t", 1)
            image = (image_dir / name).relative_to(root).as_posix()
            records.append(convert_annotations(json.loads(payload), image))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
    return records


def main(argv: list[str] | None = None) -> int:
    """转换 38 张人工标注并打印覆盖数量。"""
    parser = argparse.ArgumentParser(description="转换 PaddleOCR KIE 人工标注")
    root = Path(__file__).resolve().parents[2]
    base = root / "data/real/zzsfp_labeled"
    parser.add_argument("--source", type=Path, default=base / "zzsfp")
    parser.add_argument("--output", type=Path, default=base / "labels.jsonl")
    args = parser.parse_args(argv)
    records = convert_files([args.source / "train.json", args.source / "val.json"],
                            args.source / "imgs", args.output, root)
    counts = Counter(field for row in records for field in FIELDS if row[field] is not None)
    print(f"总数：{len(records)}")
    for field in FIELDS:
        print(f"{field}：{counts[field]}/{len(records)}")
    print(f"有 label_issues：{sum(bool(row['label_issues']) for row in records)}/{len(records)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
