"""对比已保存的字段抽取或完整审核结果。

输入两个以上评测 summary JSON，输出终端 Markdown 表格并保存同内容的 .md 文件。
"""

import argparse
import json
from pathlib import Path


# ---------- 表格 ----------


def percentage(value: float | None) -> str:
    """没有分母时留空，避免把未评测误写成零分。"""
    return f"{value:.1%}" if value is not None else "—"


def variant_summary(value: float | dict[str, float | None]) -> str:
    """抽取结果按字段均值展示；审核结果直接用结论准确率。"""
    if isinstance(value, dict):
        available = [rate for rate in value.values() if rate is not None]
        return percentage(sum(available) / len(available) if available else None)
    return percentage(value)


def comparison_table(results: list[dict]) -> str:
    """统一显示两类评测共有的配置和各自可用的指标。"""
    headers = ["模型", "Prompt", "数据目录", "n", "结论准确率", "漏拦率", "条款准确率",
               "各变体准确率", "模板兜底", "理由均分", "平均耗时", "平均 token"]
    rows = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for result in results:
        variants = result.get("variant_accuracy") or result.get("variant_field_accuracy") or {}
        variant_text = ", ".join(f"{key}: {variant_summary(value)}" for key, value in sorted(variants.items())) or "—"
        values = [str(result.get("model", "—")), str(result.get("prompt", "v1")),
                  str(result.get("data_dir") or "—"), str(result.get("total", "—")),
                  percentage(result.get("decision_accuracy")), percentage(result.get("miss_rate")),
                  percentage(result.get("policy_accuracy")), variant_text,
                  str(result.get("template_fallbacks", "—")),
                  f"{result['avg_reason_score']:.2f}/5" if result.get("avg_reason_score") is not None else "—",
                  f"{result['avg_seconds']:.3f}s" if result.get("avg_seconds") is not None else "—",
                  f"{result['avg_input_tokens'] + result['avg_output_tokens']:.1f}"
                  if result.get("avg_input_tokens") is not None and result.get("avg_output_tokens") is not None else "—"]
        rows.append("| " + " | ".join(value.replace("|", "\\|") for value in values) + " |")
    return "\n".join(rows) + "\n"


def main(argv: list[str] | None = None) -> int:
    """读取并比较至少两份汇总文件。"""
    parser = argparse.ArgumentParser(description="比较模型与提示词评测结果")
    parser.add_argument("results", type=Path, nargs="+", help="至少两个评测 JSON 文件")
    parser.add_argument("--out", type=Path, default=Path("eval/results/comparison.md"))
    args = parser.parse_args(argv)
    if len(args.results) < 2:
        parser.error("至少提供两个结果文件")
    table = comparison_table([json.loads(path.read_text("utf-8")) for path in args.results])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(table, encoding="utf-8")
    print(table, end="")
    print(f"对比已保存：{args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
