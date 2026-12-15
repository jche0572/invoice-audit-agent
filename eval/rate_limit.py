"""给批量评测的 LLM 调用统一限速并处理 429。

输入任意 LLMClient，输出同样的 JSON；抽取与判断共用同一调用间隔。
"""

from collections.abc import Callable
from time import monotonic, sleep as real_sleep

from pydantic import BaseModel

from app.llm import LLMClient, error_status


# ---------- 批量请求节奏 ----------

RATE_LIMIT_WAIT_SECONDS = 30
MAX_RATE_LIMIT_RETRIES = 2


class DailyQuotaExceeded(Exception):
    """今日模型请求额度已用完。"""

    code = 429


def is_daily_quota_error(exc: Exception) -> bool:
    """仅识别 429 中明确标明按日计算的额度错误。"""
    message = str(exc).lower()
    return getattr(exc, "code", None) == 429 and (
        "generaterequestsperday" in message or "per day" in message or "perday" in message
    )


class RateLimitedClient:
    """在每次模型调用前补足间隔，429 时最多再试两次。"""

    def __init__(
        self,
        client: LLMClient,
        interval: float = 4.0,
        sleep: Callable[[float], None] = real_sleep,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        """保存底层客户端和可注入的等待、计时函数。"""
        self.client = client
        self.model = getattr(client, "model", "unknown")
        self.cache_model = getattr(client, "cache_model", self.model)
        self.interval = interval
        self.sleep = sleep
        self.clock = clock
        self.last_started: float | None = None
        self.on_retry: Callable[[int], None] | None = None
        self.quota_exhausted = False
        # 最近一次调用里限速等待的秒数；计时时扣掉，免得把限速算成模型延迟。
        self.last_wait_seconds = 0.0

    @property
    def last_usage(self):
        """让图节点读取底层客户端最近一次响应的用量。"""
        return getattr(self.client, "last_usage", None)

    @property
    def last_attempts(self):
        """让图节点计入底层客户端的重试请求。"""
        return getattr(self.client, "last_attempts", 1)

    def generate_json(self, prompt: str, schema: type[BaseModel], pdf_bytes: bytes | None = None,
                      mime_type: str = "application/pdf") -> str:
        """限速调用模型，429 时等待后重试。"""
        retry = 0
        self.last_wait_seconds = 0.0
        while True:
            now = self.clock()
            if self.last_started is not None:
                # 免费额度每分钟上限会变；被限流时可调大 --interval。
                remaining = self.interval - (now - self.last_started)
                if remaining > 0:
                    self.sleep(remaining)
                    self.last_wait_seconds += remaining
                    now = self.clock()
            self.last_started = now
            try:
                if mime_type == "application/pdf":
                    return self.client.generate_json(prompt, schema, pdf_bytes=pdf_bytes)
                return self.client.generate_json(prompt, schema, pdf_bytes=pdf_bytes, mime_type=mime_type)
            except Exception as exc:
                if is_daily_quota_error(exc):
                    self.quota_exhausted = True
                    raise DailyQuotaExceeded(str(exc)) from exc
                if error_status(exc) != 429 or retry == MAX_RATE_LIMIT_RETRIES:
                    raise
                retry += 1
                if self.on_retry is not None:
                    self.on_retry(retry)
                self.sleep(RATE_LIMIT_WAIT_SECONDS)
                self.last_wait_seconds += RATE_LIMIT_WAIT_SECONDS
