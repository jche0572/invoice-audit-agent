"""读取报销制度版本，并按报销单提交日期选取执行标准。"""

import os
import tomllib
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class HotelLimit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    tier1: float = Field(gt=0)
    other: float = Field(gt=0)


class PolicyRules(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    effective_from: date
    expiry_days: int = Field(gt=0)
    amount_tolerance: float = Field(gt=0)
    large_amount: float = Field(gt=0)
    meal_limit_per_person: float = Field(gt=0)
    transport_limit: float = Field(gt=0)
    office_limit: float = Field(gt=0)
    tier1_cities: list[str] = Field(min_length=1)
    hotel_limit: HotelLimit


def _load_versions() -> list[PolicyRules]:
    path = Path(os.environ.get("POLICY_CONFIG", Path(__file__).resolve().parents[1] / "config/policy.toml"))
    try:
        with path.open("rb") as file:
            raw = tomllib.load(file)
        versions = [PolicyRules.model_validate(item) for item in raw["versions"]]
        if not versions:
            raise ValueError("至少需要一个制度版本")
        dates = [version.effective_from for version in versions]
        if len(dates) != len(set(dates)):
            raise ValueError("生效日期 effective_from 不能重复")
        return sorted(versions, key=lambda version: version.effective_from)
    except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError, ValidationError, ValueError) as exc:
        raise ValueError(f"报销制度配置错误（{path}）：{exc}；请检查字段类型、正数限额与天数、生效日期及城市列表") from exc


_VERSIONS = _load_versions()  # 启动时校验全部版本，配置错误立即报错。


def rules_for(day: date) -> PolicyRules:
    """按提交日期取当时已生效的最新制度。"""
    for version in reversed(_VERSIONS):
        if version.effective_from <= day:
            return version
    raise ValueError(f"提交日期 {day} 早于所有报销制度版本的生效日期")


# 兼容旧调用方；审核工具必须调用 rules_for。
_LATEST = _VERSIONS[-1]
EXPIRY_DAYS = _LATEST.expiry_days
AMOUNT_TOLERANCE = _LATEST.amount_tolerance
LARGE_AMOUNT = _LATEST.large_amount
MEAL_LIMIT_PER_PERSON = _LATEST.meal_limit_per_person
TIER1_CITIES = _LATEST.tier1_cities
HOTEL_LIMIT = _LATEST.hotel_limit.model_dump()
TRANSPORT_LIMIT = _LATEST.transport_limit
OFFICE_LIMIT = _LATEST.office_limit
