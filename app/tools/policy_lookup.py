"""制度检索工具：按编号读取 data/policy.md 的 P01–P13 原文。

输入制度编号，返回标题和正文；编号不存在时抛出 KeyError。
阶段 4 仍按编号检索制度原文。
"""

import re
from functools import cache
from pathlib import Path


# ---------- 制度条文 ----------

# 从 app/tools/ 定位到项目根目录下的制度文件。
POLICY_PATH = Path(__file__).resolve().parents[2] / "data" / "policy.md"


@cache
def load_policies() -> dict[str, str]:
    """解析制度文件并缓存每条制度的标题和正文。"""
    policies: dict[str, str] = {}
    policy_id: str | None = None
    title = ""
    body: list[str] = []
    for line in POLICY_PATH.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"\*\*(P\d{2}) (.+)\*\*", line)
        if match:
            if policy_id is not None:
                policies[policy_id] = f"{policy_id} {title}：" + "\n".join(body)
            policy_id, title, body = match.group(1), match.group(2), []
        elif policy_id is not None and line and not line.startswith("#"):
            body.append(line)
    if policy_id is not None:
        policies[policy_id] = f"{policy_id} {title}：" + "\n".join(body)
    return policies


def get_policy(policy_id: str) -> str:
    """按编号返回制度原文，编号不存在时说明原因。"""
    policies = load_policies()
    if policy_id not in policies:
        raise KeyError(f"找不到制度条款 {policy_id}")
    return policies[policy_id]
