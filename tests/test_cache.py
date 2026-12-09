"""离线验证字段缓存只省去抽取调用，规则仍逐次运行。"""

from pathlib import Path

import pytest

from app.extraction.cache import ExtractionCache
from app.extraction.extract import extract_invoice
from app.graph.audit import build_graph
from app.schemas import Decision, ExtractionResult, Invoice
from app.service import AuditService
from eval.eval_audit import evaluate_audits, print_results
from eval.rate_limit import RateLimitedClient
from tests.test_extraction import FakeClient as ExtractionClient
from tests.test_graph import FakeClient as GraphClient, sample


@pytest.fixture
def pdf_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "invoice.pdf"
    path.write_bytes(b"%PDF-1.4 sample invoice")
    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda _path: "发票原文")
    return path


def test_second_extract_uses_cached_full_result(pdf_path: Path, tmp_path: Path) -> None:
    invoice = sample()[1].invoice
    client = ExtractionClient([invoice.model_dump_json()])
    cache = ExtractionCache(tmp_path / "cache.db")
    first = extract_invoice(pdf_path, client, cache=cache)
    second = extract_invoice(pdf_path, client, cache=ExtractionCache(tmp_path / "cache.db"))
    assert len(client.calls) == 1
    assert first.cached is False and second.cached is True
    assert second.model_copy(update={"cached": False}) == first
    assert second.raw_text == "发票原文"
    assert ExtractionResult.model_validate_json(first.model_dump_json(exclude={"cached"})).cached is False


def test_prompt_or_model_change_misses(pdf_path: Path, tmp_path: Path,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    from app.extraction import extract

    invoice = sample()[1].invoice
    client = ExtractionClient([invoice.model_dump_json()] * 4)
    cache = ExtractionCache(tmp_path / "cache.db")
    assert not extract_invoice(pdf_path, client, cache=cache).cached
    assert not extract_invoice(pdf_path, client, "v2", cache).cached
    client.model = "another-model"
    assert not extract_invoice(pdf_path, client, cache=cache).cached
    monkeypatch.setitem(extract.PROMPTS, "v1", extract.PROMPTS["v1"] + "\n新要求")
    assert not extract_invoice(pdf_path, client, cache=cache).cached
    assert len(client.calls) == 4


def test_call_failure_is_not_cached(pdf_path: Path, tmp_path: Path) -> None:
    invoice = sample()[1].invoice
    client = ExtractionClient([RuntimeError("offline"), invoice.model_dump_json()])
    cache = ExtractionCache(tmp_path / "cache.db")
    first = extract_invoice(pdf_path, client, cache=cache)
    second = extract_invoice(pdf_path, client, cache=cache)
    assert first.failure == "call" and first.invoice is None
    assert second.invoice == invoice and second.cached is False
    assert len(client.calls) == 2


def test_validation_failure_is_not_cached(pdf_path: Path, tmp_path: Path) -> None:
    invoice = sample()[1].invoice
    client = ExtractionClient(["{}", "{}", invoice.model_dump_json()])
    cache = ExtractionCache(tmp_path / "cache.db")
    assert extract_invoice(pdf_path, client, cache=cache).failure == "validation"
    assert not extract_invoice(pdf_path, client, cache=cache).cached
    assert len(client.calls) == 3


def test_graph_hit_has_no_extract_model_call(pdf_path: Path, tmp_path: Path) -> None:
    claim, label, history = sample()
    client = GraphClient(label.invoice)
    graph = build_graph(client, cache=ExtractionCache(tmp_path / "cache.db"))
    state = {"claim": claim, "pdf_path": pdf_path, "history": history}
    first = graph.invoke(state)["report"]
    second = graph.invoke(state)["report"]
    assert first.stats.steps[0].llm_calls == 1
    assert second.extraction.cached is True
    assert second.stats.steps[0].llm_calls == 0
    assert client.calls.count(Invoice) == 1


def test_service_cached_invoice_still_fails_p02(pdf_path: Path, tmp_path: Path) -> None:
    claim, label, _ = sample()
    client = GraphClient(label.invoice)
    service = AuditService(client, tmp_path / "audit.db", tmp_path / "history.json")
    first = service.submit(claim, pdf_path).report
    second = service.submit(claim, pdf_path).report
    assert first.decision == Decision.APPROVE
    assert second.decision == Decision.REJECT
    assert second.extraction.cached is True
    assert second.stats.steps[0].llm_calls == 0
    assert "P02" in second.cited_policies
    assert client.calls.count(Invoice) == 1


def test_eval_cache_summary(pdf_path: Path, tmp_path: Path,
                            capsys: pytest.CaptureFixture[str]) -> None:
    claim, label, history = sample()
    claim = claim.model_copy(update={"invoice_file": pdf_path.name})
    client = GraphClient(label.invoice)
    cache = ExtractionCache(tmp_path / "cache.db")
    extract_invoice(pdf_path, client, cache=cache)
    result = evaluate_audits(
        [(claim, label)], tmp_path, history, RateLimitedClient(client, interval=0), cache=cache,
    )
    assert result["cache_hits"] == 1
    print_results(result)
    assert "抽取缓存命中：1/1" in capsys.readouterr().out
