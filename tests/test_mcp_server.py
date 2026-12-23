"""离线验证 MCP 查询文字、只读连接和 stdio 通信。"""

import asyncio
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from app.assistant import (
    employee_history_text,
    policy_text,
    report_text,
    similar_reviews_text,
)
from app.mcp_server import create_server, open_readonly_service
from app.schemas import ReviewInput
from eval.eval_assistant import seed_service


ROOT = Path(__file__).resolve().parents[1]
TOOL_NAMES = {"get_report", "employee_history", "similar_reviews", "get_policy"}


def test_tools_match_shared_text(tmp_path: Path) -> None:
    service, audit_id = seed_service(tmp_path / "audit.db")
    audit = service.get(audit_id)

    async def check() -> None:
        async with Client(create_server(service), raise_exceptions=True) as client:
            tools = (await client.list_tools()).tools
            assert {tool.name for tool in tools} == TOOL_NAMES
            assert all(tool.annotations.read_only_hint is True for tool in tools)
            assert all(tool.annotations.open_world_hint is False for tool in tools)
            expected = {
                "get_report": ({"claim_id": f" {audit.claim_id} "}, report_text(audit)),
                "employee_history": (
                    {"employee": f" {audit.employee} "},
                    employee_history_text(service, audit.employee),
                ),
                "similar_reviews": (
                    {"policy_id": " p10 "}, similar_reviews_text(service, "P10"),
                ),
                "get_policy": ({"policy_id": " p10 "}, policy_text("P10")),
            }
            for name, (args, result_text) in expected.items():
                result = await client.call_tool(name, args)
                assert result.is_error is False
                assert result.content[0].text == result_text

    asyncio.run(check())


def test_friendly_missing_results_and_audit_id(tmp_path: Path) -> None:
    service, audit_id = seed_service(tmp_path / "audit.db")

    async def check() -> None:
        async with Client(create_server(service), raise_exceptions=True) as client:
            cases = [
                ("get_report", {"claim_id": " unknown "}, "不存在"),
                ("get_policy", {"policy_id": " p99 "}, "不存在"),
                ("employee_history", {"employee": "  "}, "缺少 employee"),
            ]
            for name, args, message in cases:
                result = await client.call_tool(name, args)
                assert result.is_error is False
                assert message in result.content[0].text
            result = await client.call_tool("get_report", {"claim_id": f" {audit_id} "})
            assert result.content[0].text == report_text(service.get(audit_id))

    asyncio.run(check())


def test_duplicate_claim_uses_latest_audit(tmp_path: Path) -> None:
    service, latest_id = seed_service(tmp_path / "audit.db")
    service.conn.execute(
        "UPDATE audits SET claim_id = ? WHERE audit_id = ?",
        ("ASSIST-0", latest_id),
    )
    service.conn.commit()
    assert service.find("ASSIST-0").audit_id == latest_id

    async def check() -> None:
        async with Client(create_server(service), raise_exceptions=True) as client:
            result = await client.call_tool("get_report", {"claim_id": "ASSIST-0"})
            assert result.content[0].text == report_text(service.get(latest_id))
            old_id = service.conn.execute(
                "SELECT audit_id FROM audits WHERE claim_id = ? AND audit_id != ?",
                ("ASSIST-0", latest_id),
            ).fetchone()[0]
            result = await client.call_tool("get_report", {"claim_id": old_id})
            assert result.content[0].text == report_text(service.get(old_id))

    asyncio.run(check())


def test_readonly_connection_rejects_write(tmp_path: Path) -> None:
    db_path = tmp_path / "audit.db"
    _, audit_id = seed_service(db_path)
    service = open_readonly_service(db_path, tmp_path / "history.json")
    assert service.find(audit_id).audit_id == audit_id
    before = service.conn.execute("SELECT COUNT(*) FROM audits").fetchone()[0]
    with pytest.raises(sqlite3.OperationalError):
        service.conn.execute(
            "INSERT INTO audits (audit_id, claim_id, invoice_no, status, created_at, updated_at) "
            "VALUES ('new', 'new', 'new', 'done', 'now', 'now')"
        )
    assert service.conn.execute("SELECT COUNT(*) FROM audits").fetchone()[0] == before


def test_missing_database_does_not_create_file(tmp_path: Path) -> None:
    db_path = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError, match="seed_demo"):
        open_readonly_service(db_path, tmp_path / "history.json")
    assert not db_path.exists()


def test_stdio_from_other_working_directory(tmp_path: Path) -> None:
    db_path = tmp_path / "audit.db"
    # 这个连接全程开着，相当于网页服务和 MCP 同时使用一个库。
    service, audit_id = seed_service(db_path)
    env = os.environ.copy()
    env["AUDIT_DB"] = str(db_path)
    env["PYTHONPATH"] = str(ROOT)
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp_server"],
        env=env,
        cwd=tmp_path,
    )

    async def check() -> None:
        async with Client(parameters, raise_exceptions=True) as client:
            assert {tool.name for tool in (await client.list_tools()).tools} == TOOL_NAMES
            result = await client.call_tool("get_policy", {"policy_id": "p10"})
            assert result.is_error is False
            assert result.content[0].text == policy_text("P10")
            result = await client.call_tool("get_report", {"claim_id": audit_id})
            assert result.is_error is False
            assert result.content[0].text == report_text(service.get(audit_id))
            service.review(audit_id, ReviewInput(decision="reject", reviewer="财务", comment="刚写入的意见"))
            result = await client.call_tool("similar_reviews", {"policy_id": "P10"})
            assert "刚写入的意见" in result.content[0].text

    asyncio.run(check())
