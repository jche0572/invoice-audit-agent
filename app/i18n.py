"""界面与说明文字的语言版本。

环境变量 APP_LANG=en 时使用英文版：英文界面、英文制度、澳元标准和英文样例发票；
未设置或为 zh 时保持原来的中文版。语言在进程启动时确定，审核规则本身不受影响。
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

LANG = "en" if os.environ.get("APP_LANG", "zh").strip().lower().startswith("en") else "zh"
IS_EN = LANG == "en"


def t(zh: str, en: str) -> str:
    """按当前语言返回对应文字。"""
    return en if IS_EN else zh


# 金额单位：中文版用「元」，英文版用澳元
def money(value: float) -> str:
    return f"${value:,.2f}" if IS_EN else f"{value:.2f} 元"


def money_limit(value: float) -> str:
    return f"${value:,.0f}" if IS_EN else f"{value:g} 元"


# 报销类别：枚举值保持中文以兼容已有数据，英文版只在显示时翻译
CATEGORY_LABELS_EN = {
    "餐饮": "Meals",
    "住宿": "Accommodation",
    "交通": "Transport",
    "办公用品": "Office supplies",
}


def category_label(value: str) -> str:
    return CATEGORY_LABELS_EN.get(value, value) if IS_EN else value


DECISION_LABELS = {
    "approve": t("通过", "Approved"),
    "reject": t("驳回", "Rejected"),
    "human_review": t("待人工复核", "Needs human review"),
}

# 制度原文与制度数值配置
POLICY_MD = ROOT / "data" / ("policy_en.md" if IS_EN else "policy.md")
POLICY_TOML = ROOT / "config" / ("policy_en.toml" if IS_EN else "policy.toml")
