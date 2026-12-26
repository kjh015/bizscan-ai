"""실행 전략 구조 비교 실험의 흐름, 재시도, 예산 차단을 확인한다. 가짜 LLM을 사용하고 OpenAI를 호출하지 않는다."""

import asyncio
import json

import pytest

from experiments.strategy_pipeline.budget import Budget, BudgetExceeded, Usage, cost_usd, usage_from_response
from experiments.strategy_pipeline.fake import FakeLlmClient, fake_directions, fake_swot
from experiments.strategy_pipeline.llm import ModelSpec, _http_attempts
from experiments.strategy_pipeline.run import execute
from experiments.strategy_pipeline.structures import find_direction_problems, run_structure


@pytest.fixture
def ledger(tmp_path):
    return tmp_path / "cost-ledger.jsonl"


def make_client(ledger, **kwargs):
    return FakeLlmClient(Budget(ledger, "phase2"), **kwargs)


def run(client, structure, model=ModelSpec("gpt-6-luna")):
    return asyncio.run(run_structure(client, fake_swot(), structure, model))


def candidate_calls(client):
    return {q: v for stage, q, v in client.calls_seen if stage == "candidate"}


@pytest.mark.parametrize(("structure", "calls"), [("A", 12), ("B", 12), ("C", 13), ("D", 13)])
def test_every_structure_returns_eight_strategies_in_fixed_order(ledger, structure, calls):
    client = make_client(ledger)

    final = run(client, structure)

    assert [f["quadrant"] for f in final] == ["SO", "SO", "ST", "ST", "WO", "WO", "WT", "WT"]
    assert [f["id"] for f in final] == list(range(1, 9))
    assert len(client.calls_seen) == calls
    assert client.recorder.issues == []


def test_a_passes_all_previously_selected_titles(ledger):
    client = make_client(ledger)

    run(client, "A")

    assert [len(v["previous_strategies"]) for v in candidate_calls(client).values()] == [0, 2, 4, 6]


def test_b_runs_disjoint_pairs_and_passes_first_wave_titles(ledger):
    client = make_client(ledger)

    run(client, "B")

    calls = candidate_calls(client)
    assert list(calls) == ["SO", "WT", "ST", "WO"]
    first_wave = ["SO 전략 0", "SO 전략 1", "WT 전략 0", "WT 전략 1"]
    assert calls["SO"]["previous_strategies"] == calls["WT"]["previous_strategies"] == []
    assert calls["ST"]["previous_strategies"] == calls["WO"]["previous_strategies"] == first_wave
    # 2차의 첫 호출은 1차의 마지막 호출이 끝난 뒤에 나간다
    order = [q for _, q, _ in client.calls_seen]
    assert set(order[:6]) == {"SO", "WT"} and set(order[6:]) == {"ST", "WO"}


def overlapping_directions():
    response = fake_directions()
    response.directions[-1].title = response.directions[0].title
    return response


@pytest.mark.parametrize("bad", [fake_directions(5), overlapping_directions()], ids=["모자람", "겹침"])
def test_c_calls_directions_once_more_when_check_fails(ledger, bad):
    client = make_client(ledger, direction_responses=[bad, fake_directions()])

    final = run(client, "C")

    assert [s for s, _, _ in client.calls_seen].count("direction") == 2
    assert client.recorder.direction_retries == 1
    assert not client.recorder.fell_back_to_a
    assert len(final) == 8


def test_c_falls_back_to_a_and_counts_as_incomplete_when_check_fails_twice(ledger):
    client = make_client(ledger, direction_responses=[fake_directions(5), fake_directions(5), fake_directions()])

    result = asyncio.run(execute(client, fake_swot(), "C", ModelSpec("gpt-6-luna"), {}))

    assert [s for s, _, _ in client.calls_seen].count("direction") == 2
    assert result["fell_back_to_a"] and not result["complete"]
    assert len(result["final"]) == 8


def test_direction_check_accepts_different_titles_and_rejects_reworded_ones():
    directions = fake_directions().directions
    assert find_direction_problems(directions) == []

    directions[0].title = "저녁 가성비 실속 세트 출시"
    directions[7].title = "저녁 가성비 실속 세트 판매"
    assert len(find_direction_problems(directions)) == 1


def test_c_keeps_direction_title_and_id_when_llm_changes_them(ledger):
    class Renaming(FakeLlmClient):
        def _respond(self, schema, stage, quadrant, v):
            response = super()._respond(schema, stage, quadrant, v)
            if stage == "candidate":
                response.candidates[0].id, response.candidates[0].title = 999, "바꾼 제목"
            return response

    client = Renaming(Budget(ledger, "phase2"))

    final = run(client, "C")

    titles = {d["title"] for d in client.recorder.directions[0]}
    assert all(f["title"] in titles for f in final)
    assert sum("제목을 바꿨다" in i for i in client.recorder.issues) == 4


def test_only_direction_call_uses_upper_model_in_d(ledger):
    client = make_client(ledger)

    run(client, "D", ModelSpec("gpt-6.1-terra", "low"))

    models = {(c["stage"], c["model"]) for c in client.recorder.calls}
    assert models == {("direction", "gpt-6.1-terra@low"), ("candidate", "gpt-6-luna@none"),
                      ("evaluate", "gpt-6-luna@none"), ("select", "gpt-6-luna@none")}


@pytest.mark.parametrize("structure", ["A", "C"])
def test_budget_stops_before_calling_when_limit_would_be_exceeded(ledger, structure):
    budget = Budget(ledger, "phase2", phase_limits={"phase2": 0.0045})
    client = FakeLlmClient(budget)
    invoked = []
    original = client.invoke_model

    async def counting(*args):
        invoked.append(1)
        return await original(*args)

    client.invoke_model = counting

    with pytest.raises(BudgetExceeded):
        asyncio.run(execute(client, fake_swot(), structure, ModelSpec("gpt-6-luna"), {}))

    assert 0 < len(invoked) < 12
    assert budget.phase_total <= 0.0045
    assert budget.reserved == pytest.approx(0)


def test_budget_continues_from_ledger(ledger):
    first = Budget(ledger, "phase1")
    first.reserve(0.05)
    first.settle(0.05, 0.04, {"run_id": "x"})

    second = Budget(ledger, "phase1")

    assert (second.total, second.phase_total) == (0.04, 0.04)
    assert Budget(ledger, "phase2").phase_total == 0
    with pytest.raises(BudgetExceeded):
        second.check(0.07)


@pytest.mark.parametrize("sent", [True, False], ids=["전송함", "전송하지 못함"])
def test_failed_call_is_charged_at_reserved_amount_only_when_sent(ledger, sent):
    client = make_client(ledger)

    async def broken(*args):
        if sent:
            _http_attempts.get().append(0.0)
        raise TimeoutError("응답 없음")

    client.invoke_model = broken

    result = asyncio.run(execute(client, fake_swot(), "A", ModelSpec("gpt-6-luna"), {}))

    assert result["errors"] == ["TimeoutError: 응답 없음"]
    entry = json.loads(ledger.read_text(encoding="utf-8"))
    assert entry["cost_is_estimate"] == sent
    assert (entry["cost_usd"] > 0) == sent
    assert result["cost_usd"] == entry["cost_usd"]


def test_cost_separates_cached_and_cache_write_tokens():
    usage = usage_from_response({
        "prompt_tokens": 1000, "completion_tokens": 200,
        "prompt_tokens_details": {"cached_tokens": 600, "cache_write_tokens": 300},
    })

    assert usage == Usage(1000, 600, 300, 200, 0)
    assert cost_usd("gpt-6-luna", usage) == pytest.approx((100 * 0.1 + 600 * 0.01 + 300 * 0.125 + 200 * 0.5) / 1e6)
