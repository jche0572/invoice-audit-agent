"""验证制度配置、生效日期和制度原文中的数字一致。"""

import importlib
import re
from datetime import date
from pathlib import Path

import pytest

import app.policy_rules as policy_rules
from app.schemas import Decision
from app.tools.rule_check import check_rules
from tests.test_tools import sample


def test_default_rules():
    """首版数值与原有制度常量一致。"""
    rules = policy_rules.rules_for(date(2026, 1, 1))
    assert rules.expiry_days == 90
    assert rules.amount_tolerance == 0.01
    assert rules.large_amount == 5000
    assert rules.meal_limit_per_person == 200
    assert rules.transport_limit == 300
    assert rules.office_limit == 2000
    assert rules.tier1_cities == ["北京", "上海", "广州", "深圳"]
    assert rules.hotel_limit.tier1 == 600
    assert rules.hotel_limit.other == 400


@pytest.fixture
def custom_config(tmp_path, monkeypatch):
    """临时切换配置，测试后恢复模块级版本与兼容常量。"""
    path = tmp_path / "policy.toml"
    monkeypatch.setenv("POLICY_CONFIG", str(path))
    yield path
    monkeypatch.delenv("POLICY_CONFIG")
    importlib.reload(policy_rules)


def test_effective_date(custom_config):
    """同一餐费按提交日期分别适用旧版和新版。"""
    old = Path("config/policy.toml").read_text(encoding="utf-8")
    new = old[old.index("\n[[versions]]") + 1:].replace("2026-01-01", "2027-01-01").replace(
        "meal_limit_per_person = 200", "meal_limit_per_person = 250"
    )
    custom_config.write_text(old.rstrip() + "\n\n" + new, encoding="utf-8")
    importlib.reload(policy_rules)
    invoice, claim = sample(
        {"pre_tax_amount": 220, "total_amount": 220, "issue_date": date(2026, 12, 30)},
        {"claim_amount": 220, "attendees": 1, "submit_date": date(2026, 12, 31)},
    )
    assert check_rules(invoice, claim)[0].decision == Decision.REJECT
    assert check_rules(invoice, claim.model_copy(update={"submit_date": date(2027, 1, 1)})) == []


@pytest.mark.parametrize("change,match", [
    ("meal_limit_per_person = -1", "正数"),
    ('effective_from = "2026-01-01"', "生效日期"),
    ("effective_from = 2026-01-01", "生效日期"),
])
def test_invalid_config(custom_config, change, match):
    """限额为负或版本日期重复时，加载配置立即失败。"""
    original = Path("config/policy.toml").read_text(encoding="utf-8")
    if change == "effective_from = 2026-01-01":
        original = original.rstrip() + "\n\n" + original[original.index("\n[[versions]]") + 1:]
    else:
        key = change.split(" = ")[0]
        original = re.sub(rf"{key} = [^\n]+", change, original, count=1)
    custom_config.write_text(original, encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        importlib.reload(policy_rules)


def test_day_before_first_version():
    """早于首版生效日期的提交单不能套用未来标准。"""
    with pytest.raises(ValueError, match="早于所有报销制度版本"):
        policy_rules.rules_for(date(2025, 12, 31))


def test_policy_text_matches_latest_config():
    """制度原文中的限额、时限与当前最新配置保持一致。"""
    rules = policy_rules._VERSIONS[-1]
    text = Path("data/policy.md").read_text(encoding="utf-8")
    sections = dict(re.findall(r"\*\*(P\d+)[^*]*\*\*\n(.*?)(?=\n\*\*P|\n##|\Z)", text, re.S))
    def numbers(policy):
        return [float(value.replace(",", "")) for value in re.findall(r"\d[\d,]*(?:\.\d+)?", sections[policy])]

    assert rules.expiry_days in numbers("P01")
    assert rules.meal_limit_per_person in numbers("P05")
    assert numbers("P06") == [rules.hotel_limit.tier1, rules.hotel_limit.other]
    assert all(city in sections["P06"] for city in rules.tier1_cities)
    assert numbers("P07") == [rules.transport_limit]
    assert numbers("P08") == [rules.office_limit]
    assert numbers("P11") == [rules.large_amount]
