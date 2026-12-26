"""실행 전략 단계의 처리 순서, 응답 검사와 재시도, 실패했을 때의 취소를 확인한다."""

import asyncio

import pytest

from app.services import action_plan_service
from tests.fake_chains import CallbackRecorder, FakeChains, fake_swot


@pytest.fixture
def chains(monkeypatch):
    fake = FakeChains()
    fake.install(monkeypatch, action_plan_service)
    return fake


@pytest.fixture
def callbacks(monkeypatch):
    recorder = CallbackRecorder()
    monkeypatch.setattr(action_plan_service, "send_callback", recorder)
    return recorder


def run():
    async def scenario():
        await action_plan_service.create_action_plan(
            swot_data=fake_swot(), action_plan_callback_url="plan", action_detail_callback_url="detail",
            fail_callback_url="fail", request_id="request-1",
        )
        # 취소되지 않은 호출이 있으면 여기에서 끝까지 실행된다
        await asyncio.sleep(0.1)

    asyncio.run(scenario())


def test_paired_mode_runs_disjoint_pairs_and_passes_first_wave_titles(chains, callbacks):
    run()

    order = [key for stage, key in chains.calls if stage != "action_detail"]
    assert set(order[:6]) == {"SO", "WT"} and set(order[6:]) == {"ST", "WO"}
    # 두 조합이 함께 시작한다
    assert chains.calls[:2] == [("candidate", "SO"), ("candidate", "WT")]
    first_wave = ["SO 전략 0", "SO 전략 1", "WT 전략 0", "WT 전략 1"]
    assert chains.previous == {"SO": [], "WT": [], "ST": first_wave, "WO": first_wave}


def test_sequential_mode_keeps_previous_order(chains, callbacks, monkeypatch):
    monkeypatch.setenv("ACTION_PLAN_MODE", "sequential")

    run()

    assert [key for stage, key in chains.calls if stage == "candidate"] == ["SO", "ST", "WO", "WT"]
    assert [len(titles) for titles in chains.previous.values()] == [0, 2, 4, 6]


@pytest.mark.parametrize("mode", ["paired", "sequential"])
def test_callbacks_keep_order_and_ids_in_both_modes(chains, callbacks, monkeypatch, mode):
    monkeypatch.setenv("ACTION_PLAN_MODE", mode)

    run()

    assert [url for url, _ in callbacks.sent] == ["plan", "detail"]
    assert callbacks.statuses == ["ACTION_DETAIL_PROCESSING", "COMPLETED"]
    selections = callbacks.sent[0][1].result.final_select.selections
    plans = callbacks.sent[1][1].result.action_plan.plans
    assert [s.title[:2] for s in selections] == ["SO", "SO", "ST", "ST", "WO", "WO", "WT", "WT"]
    assert [s.id for s in selections] == [p.id for p in plans] == list(range(1, 9))
    assert [s.title for s in selections] == [p.title for p in plans]


def test_unknown_mode_is_rejected(monkeypatch):
    monkeypatch.setenv("ACTION_PLAN_MODE", "parallel")

    with pytest.raises(RuntimeError, match="ACTION_PLAN_MODE"):
        action_plan_service.get_waves()


def _drop_last(items):
    items.pop()


def _unknown_id(items):
    items[0].id = 999


def _duplicate_first(items):
    items[1].id = items[0].id


BROKEN = [
    pytest.param("candidate", "SO", "candidates", _drop_last, id="후보가 3개다"),
    pytest.param("candidate", "SO", "candidates", _unknown_id, id="후보의 ID가 다르다"),
    pytest.param("evaluate", "SO", "evaluations", _drop_last, id="평가가 모자라다"),
    pytest.param("evaluate", "SO", "evaluations", _unknown_id, id="없는 후보를 평가했다"),
    pytest.param("final_select", "SO", "selections", _drop_last, id="전략을 1개만 선정했다"),
    pytest.param("final_select", "SO", "selections", _unknown_id, id="없는 후보를 선정했다"),
    pytest.param("final_select", "SO", "selections", _duplicate_first, id="같은 후보를 두 번 선정했다"),
    pytest.param("action_detail", "3", "plans", _drop_last, id="세부 계획이 비었다"),
    pytest.param("action_detail", "3", "plans", _unknown_id, id="세부 계획의 ID가 다르다"),
]


def break_response(chains, stage, key, field, change, times):
    remaining = [times]

    async def override(called_stage, called_key, response):
        if (called_stage, called_key) == (stage, key) and remaining[0]:
            remaining[0] -= 1
            change(getattr(response, field))

    chains.override = override


@pytest.mark.parametrize(("stage", "key", "field", "change"), BROKEN)
def test_broken_response_is_requested_once_more(chains, callbacks, stage, key, field, change):
    break_response(chains, stage, key, field, change, times=1)

    run()

    assert chains.calls.count((stage, key)) == 2
    assert callbacks.statuses == ["ACTION_DETAIL_PROCESSING", "COMPLETED"]


@pytest.mark.parametrize(("stage", "key", "field", "change"), BROKEN)
def test_response_broken_twice_fails_analysis_once(chains, callbacks, stage, key, field, change):
    break_response(chains, stage, key, field, change, times=2)

    run()

    assert chains.calls.count((stage, key)) == 2
    assert callbacks.statuses[-1] == "FAILED"
    assert callbacks.statuses.count("FAILED") == 1 and "COMPLETED" not in callbacks.statuses


@pytest.mark.parametrize(("stage", "failing", "expected"), [
    ("candidate", "SO", {"WT"}),
    ("action_detail", "1", {str(i) for i in range(2, 9)}),
])
def test_failure_cancels_calls_running_together(chains, callbacks, stage, failing, expected):
    async def override(called_stage, key, response):
        if called_stage == stage:
            if key == failing:
                raise ConnectionError("LLM 호출 실패")
            await asyncio.sleep(0.05)

    chains.override = override

    run()

    assert {key for called, key in chains.cancelled if called == stage} == expected
    assert callbacks.statuses.count("FAILED") == 1
