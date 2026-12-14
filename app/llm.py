"""定义抽取与判断共用的 LLM 接口，并提供 Gemini 客户端。

输入提示词、Pydantic 输出模型和可选文件字节及媒体类型，返回 JSON 字符串。
Protocol 让离线测试使用假客户端；更换模型供应商只需实现同一个方法。
"""

import os
from collections.abc import Callable
from dataclasses import dataclass
from threading import local
from time import sleep as real_sleep
from typing import Protocol

from dotenv import load_dotenv
from pydantic import BaseModel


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
            raise ValueError("缺少 GEMINI_API_KEY，请复制 .env.example 为 .env 并在 .env 中填写密钥")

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
