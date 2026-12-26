"""분석 1건에 쓴 OpenAI 호출 수, 토큰, 비용을 모아 로그 한 줄로 남긴다. 프롬프트와 응답 원문은 남기지 않는다."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from langchain_core.callbacks import AsyncCallbackHandler

from app.core.logger import logger

# 모델을 바꾸면 요금도 함께 확인한다. 100만 토큰당 달러이며 2026-12-24 공식 요금표 기준이다
LLM_MODEL = "gpt-6-luna"
EMBEDDING_MODEL = "text-embedding-3-small"


@dataclass(frozen=True)
class Price:
    input: float
    cached_input: float = 0.0
    cache_write: float = 0.0
    output: float = 0.0


PRICES = {
    LLM_MODEL: Price(input=0.10, cached_input=0.01, cache_write=0.125, output=0.50),
    EMBEDDING_MODEL: Price(input=0.02),
}


@dataclass
class UsageTracker:
    """분석 1건의 사용량이다. 실패한 호출은 토큰을 알 수 없어 비용에 들어가지 않으므로, 실패가 있으면 비용은 실제보다 적을 수 있다."""

    calls: int = 0
    failed: int = 0
    embedding_calls: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0

    def add_llm(self, usage: dict) -> None:
        details = usage.get("prompt_tokens_details") or {}
        total = usage.get("prompt_tokens") or 0
        cached = details.get("cached_tokens") or 0
        written = details.get("cache_write_tokens") or 0
        output = usage.get("completion_tokens") or 0
        price = PRICES[LLM_MODEL]
        self.calls += 1
        self.input_tokens += total
        self.cached_tokens += cached
        self.output_tokens += output
        self.cost_usd += (
            (total - cached - written) * price.input
            + cached * price.cached_input
            + written * price.cache_write
            + output * price.output
        ) / 1_000_000

    def add_embedding(self, tokens: int) -> None:
        self.embedding_calls += 1
        self.input_tokens += tokens
        self.cost_usd += tokens * PRICES[EMBEDDING_MODEL].input / 1_000_000


_tracker: ContextVar[UsageTracker | None] = ContextVar("llm_usage_tracker", default=None)


def current_tracker() -> UsageTracker | None:
    return _tracker.get()


@contextmanager
def track_usage(request_id: str):
    """블록 안에서 부른 호출을 모으고, 성공하든 실패하든 끝날 때 한 줄로 남긴다."""
    tracker = UsageTracker()
    token = _tracker.set(tracker)
    try:
        yield tracker
    finally:
        _tracker.reset(token)
        logger.info(
            f"LLM 사용량: request_id={request_id}, calls={tracker.calls}, failed={tracker.failed}, "
            f"embedding_calls={tracker.embedding_calls}, input_tokens={tracker.input_tokens}, "
            f"cached_tokens={tracker.cached_tokens}, output_tokens={tracker.output_tokens}, "
            f"cost_usd={tracker.cost_usd:.5f}"
        )


class UsageCallbackHandler(AsyncCallbackHandler):
    """LLM 호출이 끝날 때마다 현재 분석의 사용량에 더한다."""

    async def on_llm_end(self, response, **kwargs) -> None:
        tracker = current_tracker()
        if tracker is not None:
            message = response.generations[0][0].message
            tracker.add_llm(message.response_metadata.get("token_usage") or {})

    async def on_llm_error(self, error, **kwargs) -> None:
        tracker = current_tracker()
        if tracker is not None:
            tracker.failed += 1
