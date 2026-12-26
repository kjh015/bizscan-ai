"""OpenAI를 호출하지 않는 가짜 LLM이다. --dry-run과 단위 테스트가 쓴다."""

import json

from app.schemas.action_plan_schema import CandidateResponse, EvaluateResponse, FinalSelectResponse
from app.schemas.swot_schema import SWOTResponse
from experiments.strategy_pipeline.llm import LlmClient
from experiments.strategy_pipeline.prompts import DirectionResponse
from experiments.strategy_pipeline.structures import DIRECTIONS_PER_QUADRANT, QUADRANT_ORDER

AREAS = ("상품개발", "운영", "마케팅", "고객관리", "시설개선")


def fake_swot() -> SWOTResponse:
    return SWOTResponse(**{
        name: {"type": code, "keyword": f"{code} 키워드", "description": f"{code} 설명", "diagnosis": f"{code} 진단"}
        for name, code in (("strengths", "S"), ("weaknesses", "W"), ("opportunities", "O"), ("threats", "T"))
    })


def fake_directions(per_quadrant: int = DIRECTIONS_PER_QUADRANT) -> DirectionResponse:
    # 제목끼리 글자가 겹치지 않도록 방향마다 다른 한글 글자를 쓴다
    items, code = [], 0xAC00
    for q in QUADRANT_ORDER:
        for i in range(per_quadrant):
            title = "".join(chr(code + k) for k in range(6))
            code += 6
            items.append({"quadrant": q, "title": title, "target": "주민", "area": AREAS[i % 5], "evidence": "근거"})
    return DirectionResponse(directions=items)


class FakeLlmClient(LlmClient):
    """보낸 변수를 calls_seen에 남기고 형식에 맞는 응답을 만든다."""

    def __init__(self, budget, run_id="fake", direction_responses=None):
        super().__init__(budget, run_id)
        self.calls_seen: list[tuple[str, str | None, dict]] = []
        self.direction_responses = list(direction_responses or [])

    async def call(self, stage, quadrant, prompt, schema, variables, *args, **kwargs):
        self.calls_seen.append((stage, quadrant, variables))
        self._current = (stage, quadrant, variables)
        return await super().call(stage, quadrant, prompt, schema, variables, *args, **kwargs)

    async def invoke_model(self, spec, messages, schema):
        parsed = self._respond(schema, *self._current)
        usage = {"prompt_tokens": 2000, "completion_tokens": 400}
        return parsed, usage, spec.name, None

    def _respond(self, schema, stage, quadrant, v):
        if schema is DirectionResponse:
            return self.direction_responses.pop(0) if self.direction_responses else fake_directions()
        if schema is SWOTResponse:
            return fake_swot()
        if schema is CandidateResponse:
            if "directions" in v:
                given = [(d["id"], d["title"]) for d in json.loads(v["directions"])]
            else:
                given = [(v["start_id"] + i, f"{quadrant} 전략 {i}") for i in range(4)]
            return CandidateResponse(candidates=[
                {"id": i, "title": t, "tags": ["#a", "#b", "#c"], "related_swot": list(quadrant), "reason": "이유"}
                for i, t in given
            ])
        candidates = json.loads(v["candidate_list"])
        if schema is EvaluateResponse:
            return EvaluateResponse(evaluations=[
                {"id": c["id"], "impactScore": 5, "effortScore": 5, "evaluate": "평가"} for c in candidates
            ])
        return FinalSelectResponse(selections=[
            {"id": c["id"], "title": c["title"], "tags": c["tags"], "related_swot": c["related_swot"], "final_reason": "이유"}
            for c in candidates[:2]
        ])
