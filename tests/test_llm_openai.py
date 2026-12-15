"""离线验证 OpenAI 兼容接口的请求、重试和发票抽取。"""

import base64
import io
import json

import httpx
import pytest
from reportlab.pdfgen import canvas

from app.extraction.extract import extract_invoice
from app.extraction.cache import ExtractionCache
from app.graph.audit import CountingClient
from app.llm import GeminiClient, OpenAICompatibleClient, TokenUsage, create_client, error_status
from app.schemas import Invoice


@pytest.fixture(autouse=True)
def no_dotenv_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """离线测试不读取用户的 .env。"""
    monkeypatch.setattr("app.llm.load_dotenv", lambda: False)


def mock_client(handler, **kwargs) -> OpenAICompatibleClient:
    """给 HTTP 客户端注入离线响应。"""
    return OpenAICompatibleClient(
        base_url="https://example.test/v1/",
        api_key="test-key",
        model="visual-model",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def response(content: str = "{}", usage: dict | None = None) -> httpx.Response:
    return httpx.Response(200, json={
        "choices": [{"message": {"content": content}}],
        "usage": usage or {},
    })


@pytest.mark.parametrize("mime", ["image/jpeg", "image/png"])
def test_request_shape_and_usage(mime: str) -> None:
    image = b"image bytes"

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://example.test/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-key"
        body = json.loads(request.content)
        assert body["model"] == "visual-model"
        assert body["response_format"] == {"type": "json_object"}
        assert body["temperature"] == 0
        assert body["messages"][0]["role"] == "user"
        parts = body["messages"][0]["content"]
        assert "原始提示" in parts[0]["text"]
        assert json.dumps(Invoice.model_json_schema(), ensure_ascii=False) in parts[0]["text"]
        assert parts[0]["text"].count("JSON 对象") == 1
        assert parts[1]["type"] == "image_url"
        url = parts[1]["image_url"]["url"]
        assert url.startswith(f"data:{mime};base64,")
        assert base64.b64decode(url.split(",", 1)[1]) == image
        return response("```json\n{\"ok\":true}\n```", {
            "prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15,
        })

    client = mock_client(handler)
    assert client.generate_json("原始提示", Invoice, image, mime) == '{"ok":true}'
    assert client.last_usage == TokenUsage(11, 4, 15)
    assert client.last_attempts == 1


def test_no_authorization_and_missing_usage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "Authorization" not in request.headers
        assert len(json.loads(request.content)["messages"][0]["content"]) == 1
        return response()

    client = OpenAICompatibleClient(
        base_url="http://localhost:11434/v1", api_key="", model="local",
        transport=httpx.MockTransport(handler),
    )
    assert client.generate_json("文本", Invoice) == "{}"
    assert client.last_usage == TokenUsage()


def test_scanned_pdf_sends_first_two_pages_as_png() -> None:
    stream = io.BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(50, 50))
    for index in range(3):
        pdf.drawString(5, 25, f"page {index}")
        pdf.showPage()
    pdf.save()

    def handler(request: httpx.Request) -> httpx.Response:
        parts = json.loads(request.content)["messages"][0]["content"]
        assert len(parts) == 3
        for part in parts[1:]:
            url = part["image_url"]["url"]
            assert url.startswith("data:image/png;base64,")
            assert base64.b64decode(url.split(",", 1)[1]).startswith(b"\x89PNG")
        return response()

    assert mock_client(handler).generate_json("扫描件", Invoice, stream.getvalue()) == "{}"


@pytest.mark.parametrize("status,attempts", [(503, 2), (400, 1)])
def test_http_retries_only_transient_status(status: int, attempts: int) -> None:
    calls = []
    waits = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(status)
        return response()

    client = mock_client(handler, retry_waits=(0, 0), sleep=waits.append)
    if status == 400:
        with pytest.raises(httpx.HTTPStatusError) as caught:
            client.generate_json("test", Invoice)
        assert error_status(caught.value) == 400
    else:
        assert client.generate_json("test", Invoice) == "{}"
    assert len(calls) == client.last_attempts == attempts
    assert waits == ([0] if status == 503 else [])


def test_factory_selects_provider_and_checks_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.llm.load_dotenv", lambda: False)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("LLM_MODEL", "configured")
    monkeypatch.setenv("LLM_API_KEY", "")
    client = create_client(model="override")
    assert isinstance(client, OpenAICompatibleClient)
    assert client.model == "override"
    assert client.cache_model == "openai:override"
    monkeypatch.delenv("LLM_MODEL")
    with pytest.raises(ValueError, match="LLM_MODEL"):
        create_client()
    monkeypatch.delenv("LLM_BASE_URL")
    with pytest.raises(ValueError, match="LLM_BASE_URL"):
        create_client()
    monkeypatch.setenv("LLM_PROVIDER", "other")
    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        create_client()
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("google.genai.Client", lambda **kwargs: object())
    assert isinstance(create_client(), GeminiClient)


def test_extract_invoice_with_mocked_image_response(tmp_path) -> None:
    invoice = Invoice(
        invoice_no="12345678901234567890", issue_date="2026-10-01",
        seller="甲", buyer="乙", item="服务", pre_tax_amount=100,
        tax_rate=0, tax_amount=0, total_amount=100,
    )
    image = tmp_path / "invoice.jpg"
    image.write_bytes(b"offline image")

    def handler(request: httpx.Request) -> httpx.Response:
        parts = json.loads(request.content)["messages"][0]["content"]
        assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        return response(invoice.model_dump_json())

    result = extract_invoice(image, mock_client(handler))
    assert result.invoice == invoice
    assert result.source == "image"
    assert result.attempts == 1


def test_cache_separates_providers_with_same_model(tmp_path) -> None:
    invoice = Invoice(
        invoice_no="12345678901234567890", issue_date="2026-10-01",
        seller="甲", buyer="乙", item="服务", pre_tax_amount=100,
        tax_rate=0, tax_amount=0, total_amount=100,
    )
    image = tmp_path / "invoice.png"
    image.write_bytes(b"offline image")
    cache = ExtractionCache(tmp_path / "cache.db")

    class GeminiLike:
        model = "visual-model"

        def generate_json(self, *args, **kwargs):
            return invoice.model_dump_json()

    gemini = extract_invoice(image, GeminiLike(), cache=cache)
    client = mock_client(lambda request: response(invoice.model_dump_json()))
    openai = extract_invoice(image, CountingClient(client), cache=cache)
    assert gemini.cached is False
    assert openai.cached is False
    assert extract_invoice(image, CountingClient(client), cache=cache).cached is True
