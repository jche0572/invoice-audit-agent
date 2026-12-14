"""离线验证 P14 文本规则、二次读取和审核路由。"""

from decimal import Decimal
from pathlib import Path

import pytest

from app.extraction.crosscheck import KeyFields, crosscheck, text_fields, uppercase_amount
from app.graph.audit import audit_claim
from app.llm import TokenUsage
from app.schemas import Decision, ExtractionResult, Invoice, Judgment
from app.tools.crosscheck_check import check_crosscheck
from eval.eval_crosscheck import evaluate
from eval.rate_limit import RateLimitedClient
from tests.test_graph import sample


class Client:
    model = "fake"

    def __init__(self, invoice, second=None):
        self.invoice = invoice
        self.second = second or second_read(invoice)
        self.calls = []
        self.last_usage = TokenUsage()

    def generate_json(self, prompt, schema, pdf_bytes=None, mime_type="application/pdf"):
        self.calls.append((schema, mime_type))
        self.last_usage = TokenUsage(10, 2)
        if schema is Invoice:
            return self.invoice.model_dump_json()
        if schema is Judgment:
            return Judgment(summary="已核对", reasons=["按制度处理"], escalate=False, escalate_reason=None).model_dump_json()
        if schema is KeyFields:
            if isinstance(self.second, Exception):
                raise self.second
            return self.second.model_dump_json()
        raise AssertionError(schema)


def extraction(invoice, source="text", raw_text=""):
    return ExtractionResult(invoice=invoice, source=source, raw_text=raw_text, error=None, attempts=1)


def second_read(invoice, large=None, small="", lower=None, upper="捌佰玖拾陆元柒角壹分"):
    return KeyFields(invoice_no_large=large or invoice.invoice_no, invoice_no_small=small,
                     total_amount_lowercase=lower or str(invoice.total_amount),
                     total_amount_uppercase=upper)


@pytest.mark.parametrize("text,expected", [
    ("叁仟肆佰玖拾伍圆整", Decimal("3495")),
    ("壹佰零伍元零叁分", Decimal("105.03")),
    ("捌佰玖拾陆元柒角壹分", Decimal("896.71")),
    ("壹元伍角", Decimal("1.50")),
    ("参佰贰拾壹元叁角玖分", Decimal("321.39")),
    ("人民币参仟元整", Decimal("3000")),
    ("零元整", Decimal("0")),
    ("壹贰元整", None),
])
def test_uppercase_amount(text, expected):
    assert uppercase_amount(text) == expected


def test_text_rule_hit_miss_and_legacy(tmp_path: Path):
    claim, label, _ = sample()
    number = label.invoice.invoice_no
    raw = f"发票号码 {number}\n价税合计（小写）¥1,234.50"
    found = text_fields(raw)
    assert found == {"invoice_no": number, "total_amount": 1234.5}
    assert text_fields("发票代码 123456789012345678901\n价税合计（大写）壹元") == {}
    assert text_fields("No. 01234567 № 11111111") == {"invoice_no": "01234567"}
    result = crosscheck(extraction(label.invoice, raw_text=raw), tmp_path / "missing.pdf", Client(label.invoice))
    assert result.fields["invoice_no"].consistent is True
    assert result.fields["total_amount"].consistent is False
    assert result.fields["invoice_no"].source == "text_rule"


def test_second_read_consistent_mismatch_and_failure(tmp_path: Path):
    claim, label, _ = sample()
    path = tmp_path / "invoice.png"
    path.write_bytes(b"fake-image")
    source = extraction(label.invoice, "image")
    same = crosscheck(source, path, Client(label.invoice))
    assert all(item.consistent for item in same.fields.values())
    other = second_read(label.invoice, large="00000000000000000000")
    mismatch = crosscheck(source, path, Client(label.invoice, other))
    findings = check_crosscheck(mismatch)
    assert len(findings) == 1 and findings[0].policy == "P14"
    assert findings[0].decision == Decision.HUMAN_REVIEW
    assert label.invoice.invoice_no in findings[0].message and other.invoice_no_large in findings[0].message
    failed = crosscheck(source, path, Client(label.invoice, RuntimeError("secret")))
    assert all(item.cannot_verify for item in failed.fields.values())
    assert "secret" not in str(check_crosscheck(failed))


def test_legacy_small_number_catches_repeated_large_misread(tmp_path: Path):
    claim, label, _ = sample()
    first = label.invoice.model_copy(update={"invoice_no": "12270850"})
    path = tmp_path / "invoice.png"
    path.write_bytes(b"fake-image")
    read = second_read(first, large="12270850", small="12270860")
    result = crosscheck(extraction(first, "image"), path, Client(first, read))
    checks = result.fields["invoice_no"].checks
    assert checks["invoice_no_large"] is True
    assert checks["invoice_no_small"] is False
    assert checks["invoice_no_between_locations"] is False
    assert "12270860" in check_crosscheck(result)[0].message


def test_missing_legacy_small_number_requires_review(tmp_path: Path):
    claim, label, _ = sample()
    first = label.invoice.model_copy(update={"invoice_no": "12270860"})
    path = tmp_path / "invoice.png"
    path.write_bytes(b"fake-image")
    result = crosscheck(extraction(first, "image"), path, Client(first))
    assert result.fields["invoice_no"].cannot_verify is True
    assert result.fields["invoice_no"].consistent is None
    assert check_crosscheck(result)[0].decision == Decision.HUMAN_REVIEW


def test_uppercase_amount_catches_lowercase_misread(tmp_path: Path):
    claim, label, _ = sample()
    first = label.invoice.model_copy(update={"total_amount": 896.61})
    path = tmp_path / "invoice.png"
    path.write_bytes(b"fake-image")
    read = second_read(first, lower="896.61")
    result = crosscheck(extraction(first, "image"), path, Client(first, read))
    checks = result.fields["total_amount"].checks
    assert checks["total_amount_lowercase"] is True
    assert checks["total_amount_uppercase"] is False
    assert checks["total_amount_between_forms"] is False
    assert "捌佰玖拾陆元柒角壹分" in check_crosscheck(result)[0].message


def test_unreadable_uppercase_amount_requires_review(tmp_path: Path):
    claim, label, _ = sample()
    path = tmp_path / "invoice.png"
    path.write_bytes(b"fake-image")
    result = crosscheck(extraction(label.invoice, "image"), path,
                        Client(label.invoice, second_read(label.invoice, upper="看不清")))
    assert result.fields["total_amount"].cannot_verify is True
    assert "看不清" in check_crosscheck(result)[0].message


def test_p14_routes_review_and_counts_extra_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda path: "")
    claim, label, history = sample()
    path = tmp_path / "invoice.pdf"
    path.write_bytes(b"fake-pdf")
    other = second_read(label.invoice, large="00000000000000000000")
    client = Client(label.invoice, other)
    report = audit_claim(claim, path, client, history)
    assert report.decision == Decision.HUMAN_REVIEW
    assert "P14" in report.cited_policies
    assert report.stats.llm_calls == 3
    assert next(step for step in report.stats.steps if step.step == "crosscheck").llm_calls == 1
    assert report.stats.input_tokens == 30
    monkeypatch.setenv("CROSSCHECK", "off")
    off = Client(label.invoice, other)
    report = audit_claim(claim, path, off, history)
    assert report.decision == Decision.APPROVE
    assert report.stats.llm_calls == 2
    assert all(schema is not KeyFields for schema, _ in off.calls)


def test_crosscheck_eval_partial_labels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda path: "")
    claim, label, _ = sample()
    path = tmp_path / "invoice.pdf"
    path.write_bytes(b"fake-pdf")
    wrong = second_read(label.invoice, large="00000000000000000000")
    client = RateLimitedClient(Client(label.invoice, wrong), interval=0)
    row = {"image": str(path), "invoice_no": wrong.invoice_no_large, "total_amount": None}
    result = evaluate([row], tmp_path, client, case_path=tmp_path / "cases.jsonl")
    assert result["wrong_fields"] == result["caught_fields"] == 1
    assert result["correct_fields"] == 0 and result["false_positive_rate"] is None
    assert result["extra_calls"] == 1
    assert result["path_caught"]["invoice_no_large"] == 1
    assert result["path_caught"]["invoice_no_small"] == 0


def test_crosscheck_eval_counts_small_number_and_uppercase_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda path: "")
    claim, label, _ = sample()
    first = label.invoice.model_copy(update={"invoice_no": "12270850", "total_amount": 896.61})
    path = tmp_path / "invoice.pdf"
    path.write_bytes(b"fake-pdf")
    read = second_read(first, large="12270850", small="12270860", lower="896.61")
    client = RateLimitedClient(Client(first, read), interval=0)
    row = {"image": str(path), "invoice_no": "12270860", "total_amount": 896.71}
    result = evaluate([row], tmp_path, client)
    assert result["wrong_fields"] == result["caught_fields"] == 2
    assert result["path_caught"]["invoice_no_large"] == 0
    assert result["path_caught"]["invoice_no_small"] == 1
    assert result["path_caught"]["total_amount_lowercase"] == 0
    assert result["path_caught"]["total_amount_uppercase"] == 1
