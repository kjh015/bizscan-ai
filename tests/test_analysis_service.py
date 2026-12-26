"""분석 흐름이 SWOT 생성에 실패했을 때 한 번만 알리고 끝나는지, 사용량을 한 줄로 남기는지 확인한다."""

import asyncio
import logging
from types import SimpleNamespace

import pytest

from app.schemas.analysis_schema import AnalysisStoreRequest, SummaryResponse
from app.schemas.catchphrase_schema import CatchphraseResponse
from app.services import analysis_service, swot_service
from tests.fake_chains import CallbackRecorder, fake_swot

CALLBACK = "http://localhost:8080/api/analysis/callback"


def make_request() -> AnalysisStoreRequest:
    return AnalysisStoreRequest(
        storeId=1, name="문화제빵", address="서울 성동구 성수동1가", category="카페/베이커리", categoryDetail="베이커리/디저트",
        price="1만원 미만", target="동네 주민", painPoint="고객 유입", signature="마늘빵", tags=[], requestId="request-1",
        swotCallbackUrl=f"{CALLBACK}/swots", actionPlanCallbackUrl=f"{CALLBACK}/action-plans",
        actionDetailCallbackUrl=f"{CALLBACK}/action-details", failCallbackUrl=f"{CALLBACK}/fail",
    )


@pytest.fixture
def flow(monkeypatch):
    """외부 호출을 모두 대신한다. 실행 전략 단계와 벡터 적재는 호출 여부만 기록한다."""
    state = SimpleNamespace(callbacks=CallbackRecorder(), started=[], swot_error=None)

    async def summary(request):
        return SummaryResponse(
            mainAgeGroup="20대", mainGender="여성", peakTime="14~17시", avgDailyPop=1, competitorCount=1,
            competitionLevel="MID", avgMonthIncome=1, mainHousingType="아파트", topHashtags="#성수", myReviewCount=1,
            avgCompReviewCount=1.0, myRating=4.5,
        )

    async def swot(inputs):
        if state.swot_error:
            raise state.swot_error
        return fake_swot()

    async def catchphrase(inputs):
        return CatchphraseResponse(catchphrase="문구")

    async def ingest(request):
        state.started.append("ingest")

    async def action_plan(**kwargs):
        state.started.append("action_plan")

    monkeypatch.setattr(analysis_service, "get_summary_data", summary)
    monkeypatch.setattr(analysis_service, "create_action_plan", action_plan)
    monkeypatch.setattr(analysis_service, "vector_service", SimpleNamespace(ingest_store_swot=ingest))
    monkeypatch.setattr(swot_service, "swot_chain", SimpleNamespace(ainvoke=swot))
    monkeypatch.setattr(swot_service, "catchphrase_chain", SimpleNamespace(ainvoke=catchphrase))
    for module in (analysis_service, swot_service):
        monkeypatch.setattr(module, "send_callback", state.callbacks)
    return state


def test_swot_failure_is_reported_once_and_stops_the_flow(flow):
    flow.swot_error = TimeoutError("응답 없음")

    asyncio.run(analysis_service.run_analysis_flow(make_request()))

    assert flow.callbacks.statuses == ["SWOT_PROCESSING", "FAILED"]
    assert flow.started == []


def test_successful_swot_continues_to_action_plan(flow):
    asyncio.run(analysis_service.run_analysis_flow(make_request()))

    assert flow.callbacks.statuses == ["SWOT_PROCESSING", "ACTION_PLAN_PROCESSING"]
    assert flow.started == ["ingest", "action_plan"]


@pytest.mark.parametrize("error", [None, TimeoutError("응답 없음")], ids=["성공", "실패"])
def test_usage_is_logged_in_one_line(flow, caplog, error):
    flow.swot_error = error

    with caplog.at_level(logging.INFO, logger="app"):
        asyncio.run(analysis_service.run_analysis_flow(make_request()))

    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("LLM 사용량")]
    assert len(lines) == 1 and "request_id=request-1" in lines[0]
