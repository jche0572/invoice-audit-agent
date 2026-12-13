"""将复核字段更正导出为真实发票评测标注。

同一发票的多次更正合并；未更正字段留空，不进入评测分母。
"""

import argparse
import json
import sqlite3
from pathlib import Path

from app.schemas import Invoice


# ---------- 更正导出 ----------


def export_corrections(db_path: Path, output: Path) -> list[dict]:
    """按记录顺序合并，同一字段后一次更正覆盖前一次。"""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM field_corrections ORDER BY created_at, id").fetchall()
    labels = {}
    for row in rows:
        image = row["invoice_file"]
        label = labels.setdefault(image, {"image": image, "label_source": "review",
                                          **{field: None for field in Invoice.model_fields}})
        field = row["field"]
        value = row["corrected_value"]
        if field in {"pre_tax_amount", "tax_rate", "tax_amount", "total_amount"}:
            value = float(value)
        label[field] = value
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in labels.values()), encoding="utf-8")
    return list(labels.values())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出复核更正为评测标注")
    parser.add_argument("--db", type=Path, required=True, help="审核服务 SQLite 文件")
    parser.add_argument("--out", type=Path, required=True, help="标注 JSONL 输出位置")
    args = parser.parse_args(argv)
    labels = export_corrections(args.db, args.out)
    print(f"已导出 {len(labels)} 张发票：{args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
