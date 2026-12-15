"""定义抽取与判断共用的 LLM 接口，并提供模型客户端。

输入提示词、Pydantic 输出模型和可选文件字节及媒体类型，返回 JSON 字符串。
Protocol 让离线测试使用假客户端；更换模型供应商只需实现同一个方法。
"""

import base64
import io
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from threading import local
from time import sleep as real_sleep
from typing import Protocol

import httpx
import pdfplumber
from dotenv import load_dotenv
from pydantic import BaseModel

from app.i18n import t


# ---------- 客户端接口 ----------


class LLMClient(Protocol):
    """用指定的 Pydantic 模型约束 JSON 输出。"""

    def generate_json(self, prompt: str, schema: type[BaseModel], pdf_bytes: bytes | None = None,
                      mime_type: str = "application/pdf") -> str:
        """生成符合指定模型结构的 JSON 字符串。"""
        ...


@dataclass
class TokenUsage:
    """一次模型响应的输入、输出和总 token 数。"""

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


# ---------- Gemini 客户端 ----------

REQUEST_TIMEOUT_SECONDS = 60
TRANSIENT_CODES = {500, 502, 503, 504}


def error_status(exc: Exception) -> int | None:
    """读取 SDK 或 HTTP 客户端异常携带的状态码。"""
    code = getattr(exc, "code", None)
    if type(code) is not int:
        code = getattr(getattr(exc, "response", None), "status_code", None)
    return code if type(code) is int else None


class GeminiClient:
    """使用 Google 官方 SDK 生成结构化 JSON。"""

    def __init__(self, model: str | None = None, retry_waits: tuple[float, float] = (2, 5),
                 sleep: Callable[[float], None] = real_sleep) -> None:
        """读取密钥和模型名，创建 Gemini 客户端。"""
        load_dotenv()
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise ValueError(t("缺少 GEMINI_API_KEY，请复制 .env.example 为 .env 并在 .env 中填写密钥",
                               "GEMINI_API_KEY is missing; copy .env.example to .env and set the key"))

        # 模型更新换代很快，旧模型可能下线；README 有查询可用模型的命令。
        self.model = model or os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
        # 同一客户端可供多张单并发使用，每个线程保留自己的最近一次用量。
        self._usage = local()
        self.last_usage = TokenUsage()
        self.retry_waits = retry_waits
        self.sleep = sleep
        from google import genai
        from google.genai import types

        self._client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(
                # SDK 的 timeout 单位是毫秒，每次请求最多等待 60 秒。
                timeout=REQUEST_TIMEOUT_SECONDS * 1000,
                # 由 generate_json 控制重试，避免 SDK 同时重试 429 或重复计算次数。
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    def generate_json(self, prompt: str, schema: type[BaseModel], pdf_bytes: bytes | None = None,
                      mime_type: str = "application/pdf") -> str:
        """请求 Gemini 按指定模型结构返回 JSON。"""
        from google.genai import types

        contents = prompt
        if pdf_bytes is not None:
            contents = [prompt, types.Part.from_bytes(data=pdf_bytes, mime_type=mime_type)]
        self.last_attempts = 0
        for wait in (0, *self.retry_waits):
            if self.last_attempts:
                self.sleep(wait)
            self.last_attempts += 1
            try:
                response = self._client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=schema,
                    ),
                )
                break
            except Exception as exc:
                # 只有服务端 5xx 通常是短暂拥堵；额度、权限和参数错误等待也不会恢复。
                if error_status(exc) not in TRANSIENT_CODES or self.last_attempts == 3:
                    raise
        usage = getattr(response, "usage_metadata", None)
        self.last_usage = TokenUsage(
            input_tokens=getattr(usage, "prompt_token_count", None) or 0,
            output_tokens=getattr(usage, "candidates_token_count", None) or 0,
            total_tokens=getattr(usage, "total_token_count", None) or 0,
        )
        return response.text or ""

    @property
    def last_usage(self) -> TokenUsage:
        return getattr(self._usage, "value", TokenUsage())

    @last_usage.setter
    def last_usage(self, value: TokenUsage) -> None:
        self._usage.value = value

    @property
    def last_attempts(self) -> int:
        return getattr(self._usage, "attempts", 0)

    @last_attempts.setter
    def last_attempts(self, value: int) -> None:
        self._usage.attempts = value


class OpenAICompatibleClient:
    """通过兼容 Chat Completions 的接口生成 JSON。"""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        retry_waits: tuple[float, float] = (2, 5),
        sleep: Callable[[float], None] = real_sleep,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        load_dotenv()
        base_url = base_url or os.getenv("LLM_BASE_URL")
        model = model or os.getenv("LLM_MODEL")
        if not base_url:
            raise ValueError(t("缺少 LLM_BASE_URL，请配置兼容接口地址", "LLM_BASE_URL is missing; set the compatible API base URL"))
        if not model:
            raise ValueError(t("缺少 LLM_MODEL，请配置模型名称", "LLM_MODEL is missing; set the model name"))
        self.model = model
        self.cache_model = f"openai:{model}"
        self.retry_waits = retry_waits
        self.sleep = sleep
        self._usage = local()
        self.last_usage = TokenUsage()
        self.last_attempts = 0
        key = api_key if api_key is not None else os.getenv("LLM_API_KEY", "")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._client = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            timeout=REQUEST_TIMEOUT_SECONDS,
            transport=transport,
        )

    def generate_json(self, prompt: str, schema: type[BaseModel], pdf_bytes: bytes | None = None,
                      mime_type: str = "application/pdf") -> str:
        """附上 JSON Schema，将图片或扫描 PDF 转为视觉输入。"""
        instruction = t("\n\n请只输出一个符合以下 JSON Schema 的 JSON 对象，不要附加说明：\n",
                        "\n\nOutput only one JSON object matching this JSON Schema, with no extra text:\n")
        content = [{"type": "text", "text": prompt + instruction + json.dumps(
            schema.model_json_schema(), ensure_ascii=False,
        )}]
        if pdf_bytes is not None:
            images = []
            if mime_type == "application/pdf":
                with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
                    for page in pdf.pages[:2]:
                        output = io.BytesIO()
                        page.to_image(resolution=200).original.save(output, format="PNG")
                        images.append(("image/png", output.getvalue()))
            else:
                images.append((mime_type, pdf_bytes))
            for image_mime, image_bytes in images:
                url = f"data:{image_mime};base64,{base64.b64encode(image_bytes).decode('ascii')}"
                content.append({"type": "image_url", "image_url": {"url": url}})
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": content}],
            "response_format": {"type": "json_object"},
            "temperature": 0,
        }
        self.last_attempts = 0
        for wait in (0, *self.retry_waits):
            if self.last_attempts:
                self.sleep(wait)
            self.last_attempts += 1
            try:
                response = self._client.post("chat/completions", json=payload)
                response.raise_for_status()
                break
            except httpx.HTTPStatusError as exc:
                if error_status(exc) not in TRANSIENT_CODES or self.last_attempts == 3:
                    raise
        result = response.json()
        usage = result.get("usage") or {}
        self.last_usage = TokenUsage(
            input_tokens=usage.get("prompt_tokens") or 0,
            output_tokens=usage.get("completion_tokens") or 0,
            total_tokens=usage.get("total_tokens") or 0,
        )
        # 个别服务商可能返回空内容；交给后续校验按识别失败处理。
        answer = (result["choices"][0]["message"].get("content") or "").strip()
        return re.sub(r"^```(?:json)?\s*|\s*```$", "", answer, flags=re.IGNORECASE).strip()

    @property
    def last_usage(self) -> TokenUsage:
        return getattr(self._usage, "value", TokenUsage())

    @last_usage.setter
    def last_usage(self, value: TokenUsage) -> None:
        self._usage.value = value

    @property
    def last_attempts(self) -> int:
        return getattr(self._usage, "attempts", 0)

    @last_attempts.setter
    def last_attempts(self, value: int) -> None:
        self._usage.attempts = value


def create_client(model: str | None = None) -> LLMClient:
    """按环境变量选择模型供应商，保留 Gemini 为默认值。"""
    load_dotenv()
    provider = os.getenv("LLM_PROVIDER", "gemini").lower()
    if provider == "gemini":
        return GeminiClient(model=model)
    if provider == "openai":
        return OpenAICompatibleClient(model=model)
    raise ValueError(t(f"不支持的 LLM_PROVIDER：{provider}，请使用 gemini 或 openai", f"Unsupported LLM_PROVIDER: {provider}; use gemini or openai"))
