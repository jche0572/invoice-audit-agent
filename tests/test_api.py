"""离线验证 FastAPI 提交、查询、复核和错误状态码。

输入 multipart 报销单与假客户端，输出 HTTP 审核状态。
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import app, create_app
from app.schemas import ErrorType
from app.service import AuditService
from tests.test_graph import FakeClient, sample


# ---------- 接口测试 ----------


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, dict]:
    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda path: "样例发票文本")
    claim, label, _ = sample(ErrorType.CATEGORY_MISMATCH)
    service = AuditService(FakeClient(label.invoice), tmp_path / "audit.db", tmp_path / "history.json")
    return TestClient(create_app(service)), claim.model_dump(mode="json")


def submit(client: TestClient, claim: dict):
    return client.post("/audits", data={"claim": json.dumps(claim)}, files={"file": ("invoice.pdf", b"%PDF-fake", "application/pdf")})


def test_submit_list_get_review(api: tuple[TestClient, dict]) -> None:
    client, claim = api
    assert client.get("/health").json() == {"status": "ok"}
    response = submit(client, claim)
    assert response.status_code == 200
    pending = response.json()
    assert pending["status"] == "pending_review"
    assert pending["pending"]["cited_policies"] == ["P10"]
    audit_id = pending["audit_id"]
    assert len(client.get("/audits", params={"status": "pending_review"}).json()) == 1
    assert client.get(f"/audits/{audit_id}").json()["pending"] == pending["pending"]
    reviewed = client.post(f"/audits/{audit_id}/review", json={
        "decision": "reject", "reviewer": "财务", "comment": "类别有误"
    })
    assert reviewed.status_code == 200
    assert reviewed.json()["report"]["review"]["comment"] == "类别有误"
    assert client.get("/audits", params={"status": "pending_review"}).json() == []
    assert len(client.get("/audits", params={"status": "done"}).json()) == 1
    assert client.post(f"/audits/{audit_id}/review", json={
        "decision": "approve", "reviewer": "财务", "comment": "再次通过"
    }).status_code == 409


def test_imported_app_health_does_not_create_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.api.GeminiClient", lambda: (_ for _ in ()).throw(AssertionError("不应读取密钥")))
    assert TestClient(app).get("/health").json() == {"status": "ok"}


def test_missing_key_returns_503(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing_key():
        raise ValueError("缺少 GEMINI_API_KEY")

    monkeypatch.setattr("app.api.GeminiClient", missing_key)
    response = TestClient(create_app()).get("/audits")
    assert response.status_code == 503
    assert response.json()["detail"] == "缺少 GEMINI_API_KEY"


def test_duplicate_approval_returns_409(api: tuple[TestClient, dict]) -> None:
    client, claim = api
    first = submit(client, claim).json()
    second_claim = {**claim, "claim_id": "C0002"}
    second = submit(client, second_claim).json()
    assert first["status"] == second["status"] == "pending_review"
    approve = {"decision": "approve", "reviewer": "财务", "comment": "核对通过"}
    assert client.post(f"/audits/{first['audit_id']}/review", json=approve).status_code == 200
    conflict = client.post(f"/audits/{second['audit_id']}/review", json=approve)
    assert conflict.status_code == 409
    assert "不能重复通过" in conflict.json()["detail"]
    assert client.get(f"/audits/{second['audit_id']}").json()["status"] == "pending_review"


def test_employee_filter_and_own_review_conflict(api: tuple[TestClient, dict]) -> None:
    client, claim = api
    first = submit(client, claim).json()
    other = {**claim, "claim_id": "C0002", "employee": "另一员工"}
    submit(client, other)

    rows = client.get("/audits", params={"employee": claim["employee"]})
    assert rows.status_code == 200
    assert [row["audit_id"] for row in rows.json()] == [first["audit_id"]]
    assert first["employee"] == claim["employee"]

    conflict = client.post(f"/audits/{first['audit_id']}/review", json={
        "decision": "approve", "reviewer": claim["employee"], "comment": "确认"
    })
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "不能复核自己提交的报销单"
    assert client.get(f"/audits/{first['audit_id']}").json()["status"] == "pending_review"


def test_uploaded_pdf_uses_audit_id(api: tuple[TestClient, dict], tmp_path: Path) -> None:
    client, claim = api
    response = submit(client, claim)
    assert response.status_code == 200
    audit_id = response.json()["audit_id"]
    assert (tmp_path / "uploads" / f"{audit_id}.pdf").read_bytes() == b"%PDF-fake"


def test_http_errors(api: tuple[TestClient, dict]) -> None:
    client, claim = api
    assert client.get("/audits/missing").status_code == 404
    assert client.post("/audits/missing/review", json={
        "decision": "approve", "reviewer": "财务", "comment": "确认"
    }).status_code == 404
    assert client.post("/audits", data={"claim": "{}"}, files={
        "file": ("invoice.pdf", b"%PDF-fake", "application/pdf")
    }).status_code == 422
    assert submit(client, claim).status_code == 200
    audit_id = client.get("/audits").json()[0]["audit_id"]
    for body in (
        {"decision": "human_review", "reviewer": "财务", "comment": "确认"},
        {"decision": "approve", "reviewer": " ", "comment": "确认"},
        {"decision": "approve", "reviewer": "财务", "comment": " "},
    ):
        assert client.post(f"/audits/{audit_id}/review", json=body).status_code == 422
