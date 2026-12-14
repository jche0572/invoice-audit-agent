"""离线验证 PDF 文字读取、字段抽取重试和逐字段评测。

使用生成器的真实 PDF 与假客户端，不调用 Gemini，也不需要 API key。
"""

import json
from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from google import genai
from reportlab.pdfgen import canvas

from app.extraction.extract import PROMPTS, extract_invoice
from app.extraction.pdf_text import read_pdf_text
from app.graph.audit import CountingClient
from app.llm import GeminiClient
from app.schemas import Claim, ExtractionResult, Invoice, Label
from data.generate import generate
from eval import eval_audit, eval_extraction, eval_real
from eval.eval_extraction import compare_invoice


# ---------- 假客户端与样本 ----------


class FakeClient:
    """按顺序返回预设 JSON，并记录每次收到的提示词和 PDF 字节。"""

    def __init__(self, responses: list[str | Exception]) -> None:
        """保存预设输出和调用记录。"""
        self.model = "fake"
        self.responses = iter(responses)
        self.calls: list[tuple[str, bytes | None]] = []

    def generate_json(self, prompt: str, schema: type[Invoice], pdf_bytes: bytes | None = None) -> str:
        """记录输入并返回下一条预设输出。"""
        assert schema is Invoice
        self.calls.append((prompt, pdf_bytes))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


class FakeAPIError(Exception):
    """模拟带 HTTP 状态码的 Gemini 调用错误。"""

    def __init__(self, code: int | str) -> None:
        """保存模拟状态码，不发起真实请求。"""
        super().__init__("RESOURCE_EXHAUSTED")
        self.code = code


@pytest.fixture(scope="module")
def generated(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Claim, Label]:
    """生成真实发票 PDF，供文字读取与抽取测试共用。"""
    out = tmp_path_factory.mktemp("extraction")
    generate(n=3, seed=123, error_rate=0.0, out_dir=out)
    claim = Claim.model_validate_json((out / "claims.jsonl").read_text("utf-8").splitlines()[0])
    label = Label.model_validate_json((out / "labels.jsonl").read_text("utf-8").splitlines()[0])
    return out / claim.invoice_file, claim, label


def prepare_eval_data(
    generated: tuple[Path, Claim, Label],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    n: int,
) -> list[Label]:
    """把前 n 条生成样本放进临时评测目录，不复制或修改发票。"""
    source = generated[0].parent.parent
    data_dir = tmp_path / "data" / "generated"
    data_dir.mkdir(parents=True)
    claims = (source / "claims.jsonl").read_text("utf-8").splitlines()[:n]
    labels = (source / "labels.jsonl").read_text("utf-8").splitlines()[:n]
    (data_dir / "claims.jsonl").write_text("\n".join(claims) + "\n", encoding="utf-8")
    (data_dir / "labels.jsonl").write_text("\n".join(labels) + "\n", encoding="utf-8")
    (tmp_path / "eval").mkdir()
    monkeypatch.setattr(eval_extraction, "__file__", str(tmp_path / "eval" / "eval_extraction.py"))
    return [Label.model_validate_json(line) for line in labels]


# ---------- PDF 读取与抽取 ----------


def test_prompt_v4_rules_and_legacy_text() -> None:
    """v4 按发票类型取号码，旧版提示词保持评测时的原文。"""
    prompt = PROMPTS["v4"]
    assert "保留 20 位" not in prompt
    assert "全电发票（数电票）" in prompt and "20 位发票号码" in prompt
    assert "旧版增值税发票" in prompt and "通常 8 位" in prompt
    assert "发票代码" in prompt and "10 或 12 位" in prompt
    assert "不修正" in prompt and "只照抄" in prompt
    assert "合计」行的金额与税额" in prompt
    assert {
        version: sha256(PROMPTS[version].encode("utf-8")).hexdigest()
        for version in ("v1", "v2", "v3")
    } == {
        "v1": "d0fef53d0dfe89c46026194aaf0d3e8cb9251632c91e5218d0e031721a1e57c0",
        "v2": "f8fc994b917d91115280ad1313f2a4011c71f6e2c9c9ac4090e1662b22362adf",
        "v3": "ef9659be1df4daa9683a8025a7dfeb8759e6a39a2c10d89bc9b5802e7876e78c",
    }


def test_eval_prompt_options_accept_v4(tmp_path: Path) -> None:
    """两个评测入口解析 v4 时在创建客户端之前正常结束。"""
    assert eval_audit.main(["--prompt", "v4", "--n", "0"]) == 1
    labels = tmp_path / "labels.jsonl"
    labels.write_text("", encoding="utf-8")
    assert eval_real.main(["--prompt", "v4", "--labels", str(labels)]) == 1


def test_generated_pdf_has_readable_text(generated: tuple[Path, Claim, Label]) -> None:
    """真实生成的 PDF 必须能读出发票号和金额，否则文本抽取路径无效。"""
    pdf_path, _, label = generated
    text = read_pdf_text(pdf_path)
    assert label.invoice.invoice_no in text
    assert f"{label.invoice.total_amount:.2f}" in text


def test_blank_pdf_has_no_text(tmp_path: Path) -> None:
    """纯图片或空白页没有文字时，读取器应返回空字符串。"""
    pdf_path = tmp_path / "blank.pdf"
    page = canvas.Canvas(str(pdf_path))
    page.showPage()
    page.save()
    assert read_pdf_text(pdf_path) == ""


def test_extract_from_text(generated: tuple[Path, Claim, Label]) -> None:
    """可读 PDF 应把原文交给模型，一次校验得到 Invoice。"""
    pdf_path, _, label = generated
    client = FakeClient([label.invoice.model_dump_json()])
    result = extract_invoice(pdf_path, client)
    assert result.invoice == label.invoice
    assert result.source == "text"
    assert result.attempts == 1
    assert result.error is None
    assert result.failure is None
    assert result.status_code is None
    assert label.invoice.invoice_no in client.calls[0][0]
    assert client.calls[0][1] is None
    assert "不计算、不修正" in client.calls[0][0]


def test_invalid_json_retries_once(generated: tuple[Path, Claim, Label]) -> None:
    """第一次输出无效时，把 Pydantic 错误反馈给模型并重试一次。"""
    pdf_path, _, label = generated
    client = FakeClient(["not json", label.invoice.model_dump_json()])
    result = extract_invoice(pdf_path, client)
    assert result.invoice == label.invoice
    assert result.attempts == 2
    assert "上次输出未通过字段校验" in client.calls[1][0]
    assert "Invalid JSON" in client.calls[1][0]


def test_two_invalid_json_results_fail(generated: tuple[Path, Claim, Label]) -> None:
    """两次字段校验失败应返回错误，留给后续人工处理而非抛异常。"""
    pdf_path, _, _ = generated
    client = FakeClient(["bad", "still bad"])
    result = extract_invoice(pdf_path, client)
    assert result.invoice is None
    assert result.error
    assert result.failure == "validation"
    assert result.status_code is None
    assert result.attempts == 2
    assert len(client.calls) == 2


def test_model_call_failure_stops_without_retry(generated: tuple[Path, Claim, Label]) -> None:
    """网络或配置故障应返回原因和实际调用次数，避免无意义重试。"""
    pdf_path, _, _ = generated
    client = FakeClient([RuntimeError("额度已用完")])
    result = extract_invoice(pdf_path, client)
    assert result.invoice is None
    assert result.error == "模型调用失败：RuntimeError: 额度已用完"
    assert result.failure == "call"
    assert result.status_code is None
    assert result.attempts == 1
    assert len(client.calls) == 1


def test_model_call_status_code(generated: tuple[Path, Claim, Label]) -> None:
    """Gemini 错误的整数 code 才作为 HTTP 状态码保存。"""
    pdf_path, _, _ = generated
    limited = extract_invoice(pdf_path, FakeClient([FakeAPIError(429)]))
    text_code = extract_invoice(pdf_path, FakeClient([FakeAPIError("429")]))
    assert limited.failure == "call"
    assert limited.status_code == 429
    assert text_code.status_code is None


def test_empty_text_sends_pdf(generated: tuple[Path, Claim, Label], monkeypatch: pytest.MonkeyPatch) -> None:
    """扫描件没有可读文字时，应把原 PDF 字节交给模型。"""
    pdf_path, _, label = generated
    monkeypatch.setattr("app.extraction.extract.read_pdf_text", lambda _path: "")
    client = FakeClient([label.invoice.model_dump_json()])
    result = extract_invoice(pdf_path, client)
    assert result.invoice == label.invoice
    assert result.source == "pdf"
    assert result.raw_text == ""
    assert client.calls[0][1] == pdf_path.read_bytes()


def test_invoice_number_keeps_leading_zero(generated: tuple[Path, Claim, Label]) -> None:
    """发票号码必须作为字符串保存，不能丢掉前导零。"""
    pdf_path, _, label = generated
    invoice_no = "0" + label.invoice.invoice_no[1:]
    response = label.invoice.model_copy(update={"invoice_no": invoice_no}).model_dump_json()
    result = extract_invoice(pdf_path, FakeClient([response]))
    assert result.invoice is not None
    assert result.invoice.invoice_no == invoice_no
    assert len(result.invoice.invoice_no) == 20


# ---------- 评测比较与密钥 ----------


def test_compare_invoice(generated: tuple[Path, Claim, Label]) -> None:
    """全对、单字段错误和金额容差应分别得到准确的逐字段结果。"""
    expected = generated[2].invoice
    assert all(compare_invoice(expected, expected).values())

    wrong_seller = expected.model_copy(update={"seller": "另一家公司"})
    comparison = compare_invoice(expected, wrong_seller)
    assert comparison["seller"] is False
    assert all(correct for field, correct in comparison.items() if field != "seller")

    within_tolerance = expected.model_copy(update={"total_amount": expected.total_amount + 0.004})
    at_tolerance = expected.model_copy(update={"total_amount": expected.total_amount + 0.005})
    outside_tolerance = expected.model_copy(update={"total_amount": expected.total_amount + 0.01})
    assert compare_invoice(expected, within_tolerance)["total_amount"] is True
    assert compare_invoice(expected, at_tolerance)["total_amount"] is True
    assert compare_invoice(expected, outside_tolerance)["total_amount"] is False


def test_missing_key_has_chinese_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有密钥时应先给中文配置提示，且不尝试导入尚未安装的 SDK。"""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    # 避免未来用户创建的 .env 影响这个无密钥测试。
    monkeypatch.setattr("app.llm.load_dotenv", lambda: False)
    with pytest.raises(ValueError, match="请复制 .env.example 为 .env"):
        GeminiClient()


def test_gemini_client_timeout_and_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """本地 SDK 客户端应使用可用的默认模型、60 秒超时且不额外重试。"""
    options = []
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setattr("app.llm.load_dotenv", lambda: False)
    monkeypatch.setattr(genai, "Client", lambda **kwargs: options.append(kwargs) or object())
    client = GeminiClient()
    assert client.model == "gemini-3.5-flash-lite"
    assert options[0]["http_options"].timeout == 60_000
    assert options[0]["http_options"].retry_options.attempts == 1


@pytest.mark.parametrize("codes,expected_calls,expected_waits", [
    ([503, 503, None], 3, [0, 0]),
    ([429], 1, []),
    ([503, 503, 503], 3, [0, 0]),
])
def test_gemini_retries_only_server_errors(
    monkeypatch: pytest.MonkeyPatch, codes: list[int | None], expected_calls: int,
    expected_waits: list[int],
) -> None:
    """服务端短暂故障重试两次，额度错误立即返回，测试不实际等待。"""
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("app.llm.load_dotenv", lambda: False)
    client = GeminiClient(retry_waits=(0, 0), sleep=lambda seconds: waits.append(seconds))
    waits: list[float] = []
    calls = []

    def generate_content(**kwargs):
        calls.append(kwargs)
        code = codes[len(calls) - 1]
        if code is not None:
            raise FakeAPIError(code)
        return SimpleNamespace(text="{}", usage_metadata=None)

    client._client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    counted = CountingClient(client)
    if codes[-1] is None:
        assert counted.generate_json("test", Invoice) == "{}"
    else:
        with pytest.raises(FakeAPIError) as error:
            counted.generate_json("test", Invoice)
        assert error.value.code == codes[-1]
    assert len(calls) == client.last_attempts == counted.calls == expected_calls
    assert waits == expected_waits


def test_gemini_retries_http_status_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """普通 HTTP 异常的 response.status_code 也按 5xx 重试。"""
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("app.llm.load_dotenv", lambda: False)
    client = GeminiClient(retry_waits=(0, 0), sleep=lambda seconds: None)
    calls = []

    def generate_content(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            error = RuntimeError("server error")
            error.response = SimpleNamespace(status_code=502)
            raise error
        return SimpleNamespace(text="{}", usage_metadata=None)

    client._client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    assert client.generate_json("test", Invoice) == "{}"
    assert len(calls) == 2


def test_gemini_usage_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    """SDK 的空用量字段按零记录，完整响应保留总 token。"""
    from types import SimpleNamespace

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("app.llm.load_dotenv", lambda: False)
    client = GeminiClient()
    responses = iter([
        SimpleNamespace(text="{}", usage_metadata=SimpleNamespace(
            prompt_token_count=12, candidates_token_count=None, total_token_count=15)),
        SimpleNamespace(text="{}", usage_metadata=None),
    ])
    client._client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kwargs: next(responses)))
    client.generate_json("test", Invoice)
    assert (client.last_usage.input_tokens, client.last_usage.output_tokens, client.last_usage.total_tokens) == (12, 0, 15)
    client.generate_json("test", Invoice)
    assert (client.last_usage.input_tokens, client.last_usage.output_tokens, client.last_usage.total_tokens) == (0, 0, 0)


def test_eval_zero_invoices(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """--n 0 时评测应给出提示，不能做零除法或调用模型。"""
    monkeypatch.setattr(sys, "argv", ["eval_extraction", "--n", "0"])
    assert eval_extraction.main() == 1
    assert "没有可评测的发票" in capsys.readouterr().out


def test_eval_empty_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """生成数据文件为空时应提示没有发票，不计算准确率。"""
    data_dir = tmp_path / "data" / "generated"
    data_dir.mkdir(parents=True)
    (data_dir / "claims.jsonl").write_text("", encoding="utf-8")
    (data_dir / "labels.jsonl").write_text("", encoding="utf-8")
    monkeypatch.setattr(eval_extraction, "__file__", str(tmp_path / "eval" / "eval_extraction.py"))
    monkeypatch.setattr(eval_extraction, "create_client", lambda model=None: SimpleNamespace(model="fake"))
    monkeypatch.setattr(sys, "argv", ["eval_extraction", "--n", "1"])
    assert eval_extraction.main() == 1
    assert "没有可评测的发票" in capsys.readouterr().out


def test_eval_prints_one_short_error_per_failure(
    generated: tuple[Path, Claim, Label],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """模型调用失败时评测继续完成，并显示一行截断的原因。"""
    _, claim, label = generated
    data_dir = tmp_path / "data" / "generated"
    data_dir.mkdir(parents=True)
    (data_dir / "claims.jsonl").write_text(claim.model_dump_json() + "\n", encoding="utf-8")
    (data_dir / "labels.jsonl").write_text(label.model_dump_json() + "\n", encoding="utf-8")
    (tmp_path / "eval").mkdir()
    monkeypatch.setattr(eval_extraction, "__file__", str(tmp_path / "eval" / "eval_extraction.py"))
    monkeypatch.setattr(eval_extraction, "create_client", lambda model=None: SimpleNamespace(model="fake"))
    monkeypatch.setattr(
        eval_extraction,
        "extract_invoice",
        lambda pdf_path, client: ExtractionResult(
            invoice=None,
            source="text",
            raw_text="",
            error="模型调用失败：RuntimeError: " + "x" * 300,
            attempts=1,
            failure="call",
        ),
    )
    monkeypatch.setattr(sys, "argv", ["eval_extraction", "--n", "1"])
    assert eval_extraction.main() == 1
    output = capsys.readouterr().out
    lines = [line for line in output.splitlines() if " ✗ " in line]
    assert len(lines) == 1
    assert lines[0].startswith("[1/1] C0001 ✗ 模型调用失败：RuntimeError: ")
    assert len(lines[0].split(" ✗ ", 1)[1]) == 120
    assert "实际 None" not in output
    assert list((tmp_path / "eval" / "results").glob("extraction_fake_*.json"))


def test_eval_prints_success_progress(
    generated: tuple[Path, Claim, Label],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """每张发票完成后立即输出序号、单号、成功标记和耗时。"""
    _, claim, label = generated
    data_dir = tmp_path / "data" / "generated"
    data_dir.mkdir(parents=True)
    (data_dir / "claims.jsonl").write_text(claim.model_dump_json() + "\n", encoding="utf-8")
    (data_dir / "labels.jsonl").write_text(label.model_dump_json() + "\n", encoding="utf-8")
    (tmp_path / "eval").mkdir()
    monkeypatch.setattr(eval_extraction, "__file__", str(tmp_path / "eval" / "eval_extraction.py"))
    monkeypatch.setattr(eval_extraction, "create_client", lambda model=None: SimpleNamespace(model="fake"))
    monkeypatch.setattr(
        eval_extraction,
        "extract_invoice",
        lambda pdf_path, client: ExtractionResult(
            invoice=label.invoice,
            source="text",
            raw_text="",
            error=None,
            attempts=1,
        ),
    )
    clock = iter([1.0, 2.2])
    monkeypatch.setattr(eval_extraction, "perf_counter", lambda: next(clock))
    monkeypatch.setattr(sys, "argv", ["eval_extraction", "--n", "1"])
    assert eval_extraction.main() == 0
    output = capsys.readouterr().out
    assert "使用模型 fake，共 1 张发票" in output
    assert "[1/1] C0001 ✓ 1.2s" in output


# ---------- 限速和失败统计 ----------


def test_eval_retries_429_then_succeeds(
    generated: tuple[Path, Claim, Label],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """首次 429 后等 30 秒重试，成功时只计入成功抽取。"""
    label = prepare_eval_data(generated, tmp_path, monkeypatch, 1)[0]
    client = FakeClient([FakeAPIError(429), label.invoice.model_dump_json()])
    sleeps: list[float] = []
    monkeypatch.setattr(eval_extraction, "create_client", lambda model=None: client)
    monkeypatch.setattr(eval_extraction, "extract_invoice", lambda path, client: extract_invoice(generated[0], client))
    assert eval_extraction.main(["--n", "1", "--interval", "0"], sleep=sleeps.append) == 0
    output = capsys.readouterr().out
    assert sleeps == [30]
    assert "[1/1] C0001 被限流，30 秒后重试（1/2）" in output
    assert "评测 1 张：成功抽取 1 张，调用失败 0 张，校验失败 0 张" in output


def test_eval_stops_after_three_429s(
    generated: tuple[Path, Claim, Label],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """连续三次 429 后单列调用失败，不把额度问题算成字段错误。"""
    prepare_eval_data(generated, tmp_path, monkeypatch, 1)
    client = FakeClient([FakeAPIError(429) for _ in range(3)])
    sleeps: list[float] = []
    monkeypatch.setattr(eval_extraction, "create_client", lambda model=None: client)
    monkeypatch.setattr(eval_extraction, "extract_invoice", lambda path, client: extract_invoice(generated[0], client))
    assert eval_extraction.main(["--n", "1", "--interval", "0"], sleep=sleeps.append) == 1
    output = capsys.readouterr().out
    assert sleeps == [30, 30]
    assert "评测 1 张：成功抽取 0 张，调用失败 1 张，校验失败 0 张" in output
    assert "没有成功抽取的发票，无法计算准确率" in output
    result_path = next((tmp_path / "eval" / "results").glob("*.json"))
    result = json.loads(result_path.read_text("utf-8"))
    assert result["field_accuracy"] is None
    assert result["failures"][0]["claim_id"] == "C0001"
    assert result["failures"][0]["status_code"] == 429


def test_eval_accuracy_excludes_call_failures(
    generated: tuple[Path, Claim, Label],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """一张正确、一张调用失败时，准确率按成功的 1 张计算。"""
    labels = prepare_eval_data(generated, tmp_path, monkeypatch, 2)
    client = FakeClient([labels[0].invoice.model_dump_json(), FakeAPIError(503)])
    monkeypatch.setattr(eval_extraction, "create_client", lambda model=None: client)
    monkeypatch.setattr(eval_extraction, "extract_invoice", lambda path, client: extract_invoice(generated[0], client))
    assert eval_extraction.main(["--n", "2", "--interval", "0"], sleep=lambda seconds: None) == 0
    output = capsys.readouterr().out
    assert "评测 2 张：成功抽取 1 张，调用失败 1 张，校验失败 0 张" in output
    assert "整张全部正确 1/1 (100.0%)" in output
    result_path = next((tmp_path / "eval" / "results").glob("*.json"))
    result = json.loads(result_path.read_text("utf-8"))
    assert result["invoice_accuracy"] == 1.0
    assert all(rate == 1.0 for rate in result["field_accuracy"].values())
    assert result["failures"][0]["claim_id"] == "C0002"


def test_eval_counts_validation_failures(
    generated: tuple[Path, Claim, Label],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """两次 JSON 校验失败单列计数，并保存该张发票的原因。"""
    prepare_eval_data(generated, tmp_path, monkeypatch, 1)
    client = FakeClient(["bad", "still bad"])
    monkeypatch.setattr(eval_extraction, "create_client", lambda model=None: client)
    monkeypatch.setattr(eval_extraction, "extract_invoice", lambda path, client: extract_invoice(generated[0], client))
    assert eval_extraction.main(["--n", "1", "--interval", "0"], sleep=lambda seconds: None) == 1
    assert "调用失败 0 张，校验失败 1 张" in capsys.readouterr().out
    result_path = next((tmp_path / "eval" / "results").glob("*.json"))
    result = json.loads(result_path.read_text("utf-8"))
    assert result["validation_failures"] == 1
    assert result["failures"][0]["failure"] == "validation"
    assert result["failures"][0]["error"]


def test_eval_waits_only_for_remaining_interval(
    generated: tuple[Path, Claim, Label],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一张已耗时 1.5 秒时，下一张只补等 2.5 秒凑满 4 秒间隔。"""
    labels = prepare_eval_data(generated, tmp_path, monkeypatch, 2)
    client = FakeClient([label.invoice.model_dump_json() for label in labels])
    now = [0.0]
    sleeps: list[float] = []

    def fake_sleep(seconds: float) -> None:
        """记录等待时间，并推进测试用时钟。"""
        sleeps.append(seconds)
        now[0] += seconds

    def fake_extract(path: Path, fake_client: FakeClient) -> ExtractionResult:
        """模拟单次调用耗时 1.5 秒。"""
        result = extract_invoice(generated[0], fake_client)
        now[0] += 1.5
        return result

    monkeypatch.setattr(eval_extraction, "create_client", lambda model=None: client)
    monkeypatch.setattr(eval_extraction, "perf_counter", lambda: now[0])
    monkeypatch.setattr(eval_extraction, "extract_invoice", fake_extract)
    assert eval_extraction.main(["--n", "2", "--interval", "4"], sleep=fake_sleep) == 0
    assert sleeps == [2.5]
