"""离线验证 FastAPI 提交、查询、复核和错误状态码。

输入 multipart 报销单与假客户端，输出 HTTP 审核状态。
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import app, create_app
from app.schemas import ErrorType, ExtractionResult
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
    monkeypatch.setattr("app.api.create_client", lambda: (_ for _ in ()).throw(AssertionError("不应读取密钥")))
    assert TestClient(app).get("/health").json() == {"status": "ok"}


def test_missing_key_returns_503(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing_key():
        raise ValueError("缺少 GEMINI_API_KEY")

    monkeypatch.setattr("app.api.create_client", missing_key)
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


def test_submit_before_first_policy_returns_422(api: tuple[TestClient, dict], tmp_path: Path) -> None:
    client, claim = api
    claim["submit_date"] = "1900-01-01"
    response = submit(client, claim)
    assert response.status_code == 422
    assert response.json()["detail"] == "提交日期早于报销制度生效日期，请核对"
    assert not (tmp_path / "uploads").exists()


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


def test_image_upload_and_original(api: tuple[TestClient, dict], tmp_path: Path) -> None:
    """图片以 MIME 决定后缀，原件响应保持图片类型。"""
    client, claim = api
    from tests.test_graph import FakeClient
    # 现有假客户端只接受 PDF 参数，这里使用支持图片 MIME 的薄包装。
    _, label, _ = sample(ErrorType.CATEGORY_MISMATCH)
    class ImageClient(FakeClient):
        def generate_json(self, prompt, schema, pdf_bytes=None, mime_type="application/pdf"):
            return super().generate_json(prompt, schema, pdf_bytes)
    image_service = AuditService(ImageClient(label.invoice), tmp_path / "image.db", tmp_path / "history.json")
    image_api = TestClient(create_app(image_service))
    response = image_api.post("/audits", data={"claim": json.dumps(claim)}, files={"file": ("wrong.pdf", b"image-data", "image/png")})
    assert response.status_code == 200
    audit_id = response.json()["audit_id"]
    assert (tmp_path / "uploads" / f"{audit_id}.png").read_bytes() == b"image-data"
    original = image_api.get(f"/audits/{audit_id}/invoice")
    assert original.status_code == 200 and original.headers["content-type"].startswith("image/png")
    assert original.content == b"image-data"
    assert response.json()["pending"]["crosscheck"] is not None


def test_upload_size_limit(api: tuple[TestClient, dict]) -> None:
    client, claim = api
    response = client.post("/audits", data={"claim": json.dumps(claim)}, files={"file": ("large.jpg", b"x" * (10 * 1024 * 1024 + 1), "image/jpeg")})
    assert response.status_code == 413
    assert response.json()["detail"] == "单个文件不能超过 10MB"


def test_original_fallback_and_traversal(
    api: tuple[TestClient, dict], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, claim = api
    from app.schemas import Claim
    _, label, _ = sample(ErrorType.CATEGORY_MISMATCH)
    service = AuditService(FakeClient(label.invoice), tmp_path / "fallback.db", tmp_path / "history.json")
    client = TestClient(create_app(service))
    project = tmp_path / "project"
    sample_pdf = project / "data" / "generated" / "invoices" / "C0001.pdf"
    sample_pdf.parent.mkdir(parents=True)
    sample_pdf.write_bytes(b"%PDF-fake")
    (project / "README.md").write_text("outside data")
    monkeypatch.setattr("app.service.__file__", str(project / "app" / "service.py"))
    claim["invoice_file"] = "invoices/C0001.pdf"
    audit_id = service.submit(Claim.model_validate(claim), sample_pdf).audit_id
    (tmp_path / "uploads" / f"{audit_id}.pdf").unlink()
    assert client.get(f"/audits/{audit_id}/invoice").status_code == 200
    claim["invoice_file"] = "../../README.md"
    second = service.submit(Claim.model_validate({**claim, "claim_id": "C0002"}), sample_pdf).audit_id
    (tmp_path / "uploads" / f"{second}.pdf").unlink()
    assert client.get(f"/audits/{second}/invoice").status_code == 404
    assert client.get("/audits/missing/invoice").status_code == 404


def test_extract_endpoint_reuses_cache(api: tuple[TestClient, dict]) -> None:
    client, claim = api
    file = {"file": ("invoice.pdf", b"%PDF-fake", "application/pdf")}
    recognized = client.post("/invoices/extract", files=file)
    assert recognized.status_code == 200
    assert recognized.json()["invoice"]["invoice_no"] == claim["invoice_no"]
    submitted = submit(client, claim).json()
    assert submitted["pending"]["extraction"]["cached"] is True


def test_extract_failure_is_business_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, label, _ = sample()
    fake = FakeClient(label.invoice)
    fake.invoice_error = RuntimeError("secret failure")
    service = AuditService(fake, tmp_path / "audit.db", tmp_path / "history.json")
    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda path: "样例发票文本")
    response = TestClient(create_app(service)).post("/invoices/extract", files={"file": ("x.pdf", b"%PDF-fake", "application/pdf")})
    assert response.status_code == 200
    assert response.json()["invoice"] is None
    assert "secret" not in response.text


@pytest.mark.parametrize("failure,status_code,reason,message", [
    ("call", 503, "busy", "识别服务繁忙，请稍后点击重新识别；也可以直接提交，由复核员核对。"),
    ("call", 429, "unavailable", "识别服务暂不可用，可继续手动填写提交，由复核员核对。"),
    ("validation", None, "unreadable", "部分字段无法从图片中读出，请确认照片清晰完整，或手动填写后提交。"),
])
def test_extract_endpoint_failure_reasons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str,
    status_code: int | None, reason: str, message: str,
) -> None:
    """预识别只返回业务分类和中文提示，不暴露原始错误。"""
    _, label, _ = sample()
    service = AuditService(FakeClient(label.invoice), tmp_path / "audit.db", tmp_path / "history.json")
    monkeypatch.setattr(service, "extract", lambda path: ExtractionResult(
        invoice=None, source="pdf", raw_text="", error="secret 503 quota model",
        attempts=1, failure=failure, status_code=status_code,
    ))
    response = TestClient(create_app(service)).post(
        "/invoices/extract", files={"file": ("x.pdf", b"%PDF-fake", "application/pdf")},
    )
    assert response.status_code == 200
    assert response.json() == {"invoice": None, "message": message, "reason": reason}


def test_extract_missing_key_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """服务尚未配置时预识别仍提供手填提示。"""
    monkeypatch.setattr("app.api.create_client", lambda: (_ for _ in ()).throw(ValueError("secret key")))
    response = TestClient(create_app()).post(
        "/invoices/extract", files={"file": ("x.pdf", b"%PDF-fake", "application/pdf")},
    )
    assert response.json() == {
        "invoice": None,
        "message": "识别服务暂不可用，可继续手动填写提交，由复核员核对。",
        "reason": "unavailable",
    }


def test_static_mount_only_when_built(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.api as api_module
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(api_module, "ROOT", empty)
    assert TestClient(create_app()).get("/").status_code == 404
    (empty / "web" / "dist").mkdir(parents=True)
    (empty / "web" / "dist" / "index.html").write_text("<title>报销审核台</title>")
    site = TestClient(create_app())
    assert site.get("/").status_code == 200
    assert site.get("/health").json() == {"status": "ok"}


def test_sample_invoices_for_demo(api: tuple[TestClient, dict], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """演示样例：列出样例报销单并下载样例 PDF；不在样例目录或名字不合规的文件一律 404。"""
    import app.api as api_module

    client, claim = api
    samples = tmp_path / "samples"
    (samples / "invoices").mkdir(parents=True)
    (samples / "invoices" / "C0001.pdf").write_bytes(b"%PDF-sample")
    (tmp_path / "secret.pdf").write_bytes(b"secret")
    row = {**claim, "claim_id": "C0001", "invoice_file": "invoices/C0001.pdf"}
    (samples / "claims.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    monkeypatch.setattr(api_module, "SAMPLES", samples)

    listed = client.get("/samples").json()
    assert listed == [{
        "claim_id": "C0001", "submit_date": claim["submit_date"], "category": claim["category"],
        "claim_amount": claim["claim_amount"], "invoice_no": claim["invoice_no"],
        "attendees": claim["attendees"], "city": claim["city"], "nights": claim["nights"], "file": "C0001.pdf",
    }]
    response = client.get("/samples/C0001.pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content == b"%PDF-sample"
    for name in ("C0002.pdf", "secret.pdf", "..%2Fsecret.pdf", "C0001.txt"):
        assert client.get(f"/samples/{name}").status_code == 404


def test_samples_empty_without_generated_data(api: tuple[TestClient, dict], tmp_path: Path,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    import app.api as api_module

    monkeypatch.setattr(api_module, "SAMPLES", tmp_path / "missing")
    assert api[0].get("/samples").json() == []
