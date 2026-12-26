"""LLM을 호출하고 호출마다 소요 시간, 토큰, 비용, 재시도를 기록한다."""

import json
import time
from contextvars import ContextVar
from dataclasses import dataclass, field

import httpx
from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from experiments.strategy_pipeline.budget import Budget, Usage, cost_usd, usage_from_response, worst_case_usd

TIMEOUT_S = 60.0
TEMPERATURE = 0.3
# 예산을 예약할 때만 쓰는 출력 토큰 가정이다. 실제 호출의 출력 길이는 현재 앱처럼 제한하지 않는다
OUTPUT_RESERVE_TOKENS = 4_000
REASONING_RESERVE_TOKENS = 10_000


@dataclass(frozen=True)
class ModelSpec:
    name: str
    effort: str = "none"

    @property
    def label(self) -> str:
        return f"{self.name}@{self.effort}"


BASE_MODEL = ModelSpec("gpt-6-luna", "none")

_http_attempts: ContextVar[list | None] = ContextVar("http_attempts", default=None)


async def _count_attempt(request: httpx.Request) -> None:
    attempts = _http_attempts.get()
    if attempts is not None:
        attempts.append(time.perf_counter())


@dataclass
class Recorder:
    """실행 1회의 기록이다."""

    calls: list[dict] = field(default_factory=list)
    candidates: dict[str, list[dict]] = field(default_factory=dict)
    evaluations: dict[str, list[dict]] = field(default_factory=dict)
    directions: list[list[dict]] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    direction_retries: int = 0
    fell_back_to_a: bool = False


class LlmClient:
    """OpenAI를 호출한다. 테스트와 dry-run은 invoke_model만 바꾼 FakeLlmClient를 쓴다."""

    def __init__(self, budget: Budget, run_id: str):
        self.budget = budget
        self.run_id = run_id
        self.recorder = Recorder()
        self._http = httpx.AsyncClient(event_hooks={"request": [_count_attempt]}, timeout=TIMEOUT_S)
        self._models: dict[ModelSpec, ChatOpenAI] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    def _model(self, spec: ModelSpec) -> ChatOpenAI:
        if spec not in self._models:
            # 추론을 켜면 temperature를 받지 않으므로 추론을 끈 호출에만 현재 앱의 값을 넣는다
            options = {"temperature": TEMPERATURE} if spec.effort == "none" else {}
            # 재시도 횟수는 현재 앱처럼 라이브러리 기본값을 쓴다
            self._models[spec] = ChatOpenAI(
                model=spec.name,
                reasoning_effort=spec.effort,
                timeout=TIMEOUT_S,
                http_async_client=self._http,
                **options,
            )
        return self._models[spec]

    async def invoke_model(self, spec: ModelSpec, messages: list, schema: type[BaseModel]):
        """(파싱한 결과, usage, 응답의 모델 이름)을 반환한다."""
        structured = self._model(spec).with_structured_output(schema, include_raw=True)
        result = await structured.ainvoke(messages)
        meta = result["raw"].response_metadata
        return result["parsed"], meta["token_usage"], meta.get("model_name"), result["parsing_error"]

    async def call(
        self,
        stage: str,
        quadrant: str | None,
        prompt: ChatPromptTemplate,
        schema: type[BaseModel],
        variables: dict,
        spec: ModelSpec = BASE_MODEL,
    ):
        messages = prompt.format_messages(**variables)
        chars = sum(len(m.content) for m in messages) + len(json.dumps(schema.model_json_schema(), ensure_ascii=False))
        reserve_tokens = OUTPUT_RESERVE_TOKENS if spec.effort == "none" else REASONING_RESERVE_TOKENS
        expected = worst_case_usd(spec.name, chars, reserve_tokens)
        self.budget.reserve(expected)

        attempts: list = []
        token = _http_attempts.set(attempts)
        started = time.perf_counter()
        raw_usage, usage, model_name, error = None, None, None, None
        try:
            parsed, raw_usage, model_name, parsing_error = await self.invoke_model(spec, messages, schema)
            usage = usage_from_response(raw_usage)
            if parsing_error is not None:
                raise parsing_error
            if parsed is None:
                raise ValueError("구조화 출력이 비어 있다(거절 응답일 수 있다)")
            return parsed
        except BaseException as e:
            error = f"{type(e).__name__}: {e}"
            raise
        finally:
            _http_attempts.reset(token)
            duration = time.perf_counter() - started
            if usage:
                actual = cost_usd(spec.name, usage)
            else:
                # 보낸 뒤 응답을 받지 못한 호출은 과금됐을 수 있으므로 예약한 금액 전부를 쓴 것으로 적는다
                actual = expected if attempts else 0.0
            record = {
                "stage": stage,
                "quadrant": quadrant,
                "model": spec.label,
                "response_model": model_name,
                "duration_s": round(duration, 3),
                "http_attempts": len(attempts),
                "usage": vars(usage) if usage else vars(Usage()),
                "raw_usage": raw_usage,
                "cost_is_estimate": usage is None and bool(attempts),
                "error": error,
            }
            self.recorder.calls.append({**record, "started_offset": started, "cost_usd": actual})
            self.budget.settle(expected, actual, {"run_id": self.run_id, **record})
