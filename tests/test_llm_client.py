"""LLM 클라이언트의 모델, 제한 시간, 사용량 집계를 확인한다. OpenAI 대신 정해 둔 응답을 반환한다."""

import asyncio
import json

import httpx
import openai
import pytest
from langchain_core.prompts import ChatPromptTemplate

from app.core import llm_client
from app.core.llm_usage import track_usage
from app.schemas.catchphrase_schema import CatchphraseResponse

USAGE = {
    "prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200,
    "prompt_tokens_details": {"cached_tokens": 600, "cache_write_tokens": 300},
}


def make_chain(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    model = llm_client.create_chat_model(http_async_client=client)
    model.max_retries = 0
    return llm_client.build_structured_chain(
        model, ChatPromptTemplate.from_messages([("human", "{text}")]), CatchphraseResponse,
    )


def completion(request: httpx.Request) -> httpx.Response:
    message = {"role": "assistant", "content": json.dumps({"catchphrase": "문구"}, ensure_ascii=False)}
    return httpx.Response(200, json={
        "id": "x", "object": "chat.completion", "created": 0, "model": "gpt-6-luna", "usage": USAGE,
        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
    })


def test_request_uses_supported_model_without_reasoning_and_has_timeout():
    seen = []

    def handler(request):
        seen.append((json.loads(request.content), request.extensions["timeout"]))
        return completion(request)

    asyncio.run(make_chain(handler).ainvoke({"text": "안녕"}))

    body, timeout = seen[0]
    assert (body["model"], body["reasoning_effort"], body["temperature"]) == ("gpt-6-luna", "none", 0.3)
    assert timeout["read"] == llm_client.LLM_TIMEOUT_S == 30.0


def test_usage_of_parallel_calls_is_added_to_the_same_analysis():
    chain = make_chain(completion)

    async def analysis():
        with track_usage("request-1") as usage:
            async with asyncio.TaskGroup() as group:
                for _ in range(2):
                    group.create_task(chain.ainvoke({"text": "안녕"}))
        return usage

    usage = asyncio.run(analysis())

    assert (usage.calls, usage.failed) == (2, 0)
    assert (usage.input_tokens, usage.cached_tokens, usage.output_tokens) == (2000, 1200, 400)
    # 일반 입력 100, 캐시 입력 600, 캐시 쓰기 300, 출력 200토큰을 각각의 요금으로 계산한다
    assert usage.cost_usd == pytest.approx(2 * (100 * 0.10 + 600 * 0.01 + 300 * 0.125 + 200 * 0.50) / 1e6)


def test_concurrent_analyses_do_not_share_usage():
    chain = make_chain(completion)

    async def analysis(count):
        with track_usage(f"request-{count}") as usage:
            for _ in range(count):
                await chain.ainvoke({"text": "안녕"})
        return usage.calls

    async def both():
        return await asyncio.gather(analysis(1), analysis(3))

    assert asyncio.run(both()) == [1, 3]


def test_failed_call_is_counted():
    chain = make_chain(lambda request: httpx.Response(500, json={"error": {"message": "장애"}}))

    async def analysis():
        with track_usage("request-1") as usage:
            with pytest.raises(openai.InternalServerError):
                await chain.ainvoke({"text": "안녕"})
        return usage

    usage = asyncio.run(analysis())

    assert (usage.calls, usage.failed) == (0, 1)
