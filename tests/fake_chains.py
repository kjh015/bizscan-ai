"""분석 흐름 테스트에서 LLM 체인과 콜백 전송을 대신한다. OpenAI와 백엔드 서버를 호출하지 않는다."""

import asyncio
import json

from app.schemas.action_plan_schema import (
    ActionDetailResponse, ActionDetailResult, ActionPlan, CandidateResponse, CandidateResult, EvaluateResponse,
    EvaluateResult, FinalSelectResponse, FinalSelectResult,
)
from app.schemas.swot_schema import SWOTItem, SWOTResponse


def fake_swot() -> SWOTResponse:
    def item(type_):
        return SWOTItem(type=type_, keyword=type_, description="설명", diagnosis="진단")

    return SWOTResponse(strengths=item("S"), weaknesses=item("W"), opportunities=item("O"), threats=item("T"))


class FakeChains:
    """체인 네 개를 대신한다. 호출 순서와 취소된 호출을 기록하고, override로 특정 호출의 응답을 바꾼다."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.cancelled: list[tuple[str, str]] = []
        self.previous: dict[str, list[str]] = {}
        self.quadrant_of_id: dict[int, str] = {}
        # (단계, 조합 또는 전략 ID, 응답)을 받아 응답을 고치거나 예외를 던진다
        self.override = None

    def install(self, monkeypatch, module) -> None:
        for stage in ("candidate", "evaluate", "final_select", "action_detail"):
            monkeypatch.setattr(module, f"{stage}_chain", _FakeChain(self, stage))

    async def respond(self, stage: str, inputs: dict):
        response, key = getattr(self, f"_{stage}")(inputs)
        self.calls.append((stage, key))
        try:
            # 같은 차례의 호출이 서로 겹치도록 이벤트 루프에 순서를 넘긴다
            await asyncio.sleep(0.01)
            if self.override:
                response = await self.override(stage, key, response) or response
        except asyncio.CancelledError:
            self.cancelled.append((stage, key))
            raise
        return response

    def _candidate(self, inputs):
        quadrant, start = inputs["quadrant_type"], inputs["start_id"]
        self.previous[quadrant] = list(inputs["previous_strategies"])
        self.quadrant_of_id.update({i: quadrant for i in range(start, start + 4)})
        return CandidateResponse(candidates=[
            CandidateResult(id=i, title=f"{quadrant} 전략 {i - start}", reason="이유") for i in range(start, start + 4)
        ]), quadrant

    def _evaluate(self, inputs):
        ids = [c["id"] for c in json.loads(inputs["candidate_list"])]
        return EvaluateResponse(evaluations=[
            EvaluateResult(id=i, impactScore=5, effortScore=5, evaluate="평가") for i in ids
        ]), self.quadrant_of_id[ids[0]]

    def _final_select(self, inputs):
        candidates = json.loads(inputs["candidate_list"])
        return FinalSelectResponse(selections=[
            FinalSelectResult(id=c["id"], title=c["title"], final_reason="이유") for c in candidates[:2]
        ]), self.quadrant_of_id[candidates[0]["id"]]

    def _action_detail(self, inputs):
        strategy = json.loads(inputs["final_selected_strategies"])[0]
        steps = [ActionDetailResult(step=n, title="단계", description="방법", expected_outcome="결과") for n in (1, 2, 3)]
        return ActionDetailResponse(plans=[
            ActionPlan(id=strategy["id"], title=strategy["title"], action_detail=steps)
        ]), str(strategy["id"])


class _FakeChain:
    def __init__(self, chains: FakeChains, stage: str):
        self.chains, self.stage = chains, stage

    async def ainvoke(self, inputs):
        return await self.chains.respond(self.stage, inputs)


class CallbackRecorder:
    def __init__(self):
        self.sent: list[tuple[str, object]] = []

    async def __call__(self, url, payload):
        self.sent.append((str(url), payload))

    @property
    def statuses(self) -> list[str]:
        return [payload.status for _, payload in self.sent]
