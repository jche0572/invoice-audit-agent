"""离线验证复核更正、接口和真实标注导出。"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.schemas import ErrorType
from eval.eval_real import compare_field
from eval.real.export_corrections import export_corrections
from tests.test_graph import sample
from tests.test_review import service


@pytest.fixture(autouse=True)
def readable_pdf(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda path: "样例发票文本")


def test_corrections_validation_api_and_export(tmp_path: Path):
    claim, label, _ = sample(ErrorType.CATEGORY_MISMATCH)
    audit = service(tmp_path, label.invoice)
    pending = audit.submit(claim, Path("unused.pdf"))
    client = TestClient(create_app(audit))
    url = f"/audits/{pending.audit_id}/corrections"
    assert client.post(url, json={"reviewer": "财务", "field": "other", "corrected_value": "1"}).status_code == 422
    assert client.post(url, json={"reviewer": "财务", "field": "invoice_no", "corrected_value": " "}).status_code == 422
    assert client.post(url, json={"reviewer": claim.employee, "field": "invoice_no", "corrected_value": "12345678"}).status_code == 422
    assert client.post(url, json={"reviewer": "财务", "field": "total_amount", "corrected_value": "n/a"}).status_code == 422
    assert client.post("/audits/missing/corrections", json={"reviewer": "财务", "field": "invoice_no", "corrected_value": "1"}).status_code == 404
    first = client.post(url, json={"reviewer": "财务", "field": "invoice_no", "corrected_value": "01234567"})
    assert first.status_code == 200
    assert first.json()["model_value"] == label.invoice.invoice_no
    assert client.post(url, json={"reviewer": "财务", "field": "total_amount", "corrected_value": "123.45"}).status_code == 200
    assert len(client.get("/corrections").json()) == 2
    output = tmp_path / "labels.jsonl"
    rows = export_corrections(tmp_path / "audit.db", output)
    assert rows == [json.loads(output.read_text("utf-8").strip())]
    assert rows[0]["label_source"] == "review"
    assert rows[0]["invoice_no"] == "01234567" and rows[0]["total_amount"] == 123.45
    assert rows[0]["seller"] is None
    assert compare_field("invoice_no", rows[0]["invoice_no"], label.invoice.invoice_no) is False
    assert compare_field("seller", rows[0]["seller"], label.invoice.seller) is None
