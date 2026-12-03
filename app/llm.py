"""定义抽取与判断共用的 LLM 接口，并提供 Gemini 客户端。

输入提示词、Pydantic 输出模型和可选 PDF 字节，返回 JSON 字符串。
Protocol 让离线测试使用假客户端；更换模型供应商只需实现同一个方法。
"""

import os
from typing import Protocol

from dotenv import load_dotenv
from pydantic import BaseModel


# ---------- 客户端接口 ----------


class LLMClient(Protocol):
    """用指定的 Pydantic 模型约束 JSON 输出。"""

    def generate_json(self, prompt: str, schema: type[BaseModel], pdf_bytes: bytes | None = None) -> str:
        """生成符合指定模型结构的 JSON 字符串。"""
        ...


# ---------- Gemini 客户端 ----------

REQUEST_TIMEOUT_SECONDS = 60


class GeminiClient:
    """使用 Google 官方 SDK 生成结构化 JSON。"""

    def __init__(self, model: str | None = None) -> None:
        """读取密钥和模型名，创建 Gemini 客户端。"""
        load_dotenv()
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise ValueError("缺少 GEMINI_API_KEY，请复制 .env.example 为 .env 并在 .env 中填写密钥")

        # 模型更新换代很快，旧模型可能下线；README 有查询可用模型的命令。
        self.model = model or os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
        from google import genai
        from google.genai import types

        self._client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(
                # SDK 的 timeout 单位是毫秒，每次请求最多等待 60 秒。
                timeout=REQUEST_TIMEOUT_SECONDS * 1000,
                # 503 等错误最多请求两次，避免 SDK 默认重试让评测久等。
                retry_options=types.HttpRetryOptions(attempts=2),
            ),
        )

    def generate_json(self, prompt: str, schema: type[BaseModel], pdf_bytes: bytes | None = None) -> str:
        """请求 Gemini 按指定模型结构返回 JSON。"""
        from google.genai import types

        contents = prompt
        if pdf_bytes is not None:
            contents = [prompt, types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf")]
        response = self._client.models.generate_content(
            model=self.model,
            contents=contents,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=schema,
            ),
        )
        return response.text or ""
