"""在同名的 38 张发票上比较文心标注与人工标注。

复用真实发票评测的字段比较规则，人工未标字段不进入分母。
"""

import argparse
import json
from datetime import datetime
from pathlib import Path

from eval.eval_real import FIELDS, compare_field


# ---------- 标签比较 ----------

def read_labels(path: Path) -> dict[str, dict]:
    """两套图片尺寸不同，按同名文件配对。"""
    rows = (json.loads(line) for line in path.read_text("utf-8").splitlines())
    return {Path(row["image"]).name: row for row in rows}


def compare_labels(human: dict[str, dict], ernie: dict[str, dict]) -> dict:
    """以人工有值的字段作分母，文心缺值算分歧。"""
    names = sorted(human.keys() & ernie.keys())
    counts = {field: 0 for field in FIELDS}
    matches = {field: 0 for field in FIELDS}
    disagreements = []
    for name in names:
        for field in FIELDS:
            result = compare_field(field, human[name].get(field), ernie[name].get(field))
            if result is None:
                continue
            counts[field] += 1
            matches[field] += result
            if not result:
                disagreements.append({"image": name, "field": field,
                                      "human_value": human[name][field], "ernie_value": ernie[name].get(field)})
    return {
        "total_matched_images": len(names),
        "human_images": len(human),
        "ernie_images": len(ernie),
        "field_counts": counts,
        "field_matches": matches,
        "field_agreement_with_human": {field: matches[field] / counts[field] if counts[field] else None
                                       for field in FIELDS},
        "disagreements": disagreements,
    }


# ---------- 命令入口 ----------

def main(argv: list[str] | None = None) -> int:
    """比较本地标签并保存带分歧详情的 JSON。"""
    parser = argparse.ArgumentParser(description="比较文心与人工发票标注")
    root = Path(__file__).resolve().parents[2]
    parser.add_argument("--human", type=Path, default=root / "data/real/zzsfp_labeled/labels.jsonl")
    parser.add_argument("--ernie", type=Path, default=root / "data/real/zzsptfp/labels.jsonl")
    parser.add_argument("--output-dir", type=Path, default=root / "eval/results")
    args = parser.parse_args(argv)
    result = compare_labels(read_labels(args.human), read_labels(args.ernie))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    output = args.output_dir / f"real_label_check_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"匹配图片：{result['total_matched_images']}/{result['human_images']}")
    for field in FIELDS:
        count = result["field_counts"][field]
        if count:
            print(f"{field} 与人工标注一致率：{result['field_matches'][field]}/{count} ({result['field_agreement_with_human'][field]:.1%})")
    print(f"分歧：{len(result['disagreements'])} 项；结果：{output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
