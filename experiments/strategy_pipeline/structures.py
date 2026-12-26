"""비교할 구조 A·B·C·D다. 모두 run_structure(client, swot, structure, direction_model)로 실행하고 최종 전략 목록을 반환한다."""

import asyncio
import json
from dataclasses import dataclass

from app.core.prompt_templates.candidate_prompt import get_candidate_prompt
from app.core.prompt_templates.evaluate_prompt import get_evaluate_prompt
from app.core.prompt_templates.final_select_prompt import get_selection_prompt
from app.schemas.action_plan_schema import CandidateResponse, EvaluateResponse, FinalSelectResponse, FinalSelectResult
from app.schemas.swot_schema import SWOTResponse
from experiments.strategy_pipeline.llm import BASE_MODEL, LlmClient, ModelSpec
from experiments.strategy_pipeline.prompts import (
    Direction,
    DirectionResponse,
    get_concretize_prompt,
    get_direction_prompt,
    get_evaluate_six_prompt,
    get_select_six_prompt,
)

QUADRANT_ORDER = ("SO", "ST", "WO", "WT")
DIRECTIONS_PER_QUADRANT = 6
# 제목의 글자 2개 묶음이 이 비율 이상 같으면 겹치는 방향으로 본다. 표현만 조금 바꾼 제목을 잡고, 뜻만 같은 제목은 잡지 못한다
TITLE_OVERLAP_THRESHOLD = 0.7


@dataclass(frozen=True)
class Quadrant:
    type: str
    desc: str
    factor_1: str
    factor_2: str


def build_quadrants(swot: SWOTResponse) -> dict[str, Quadrant]:
    """설명 문구는 app/services/action_plan_service.py의 값과 같다."""

    def dump(item) -> str:
        return json.dumps(item.model_dump(), ensure_ascii=False)

    s, w, o, t = dump(swot.strengths), dump(swot.weaknesses), dump(swot.opportunities), dump(swot.threats)
    return {
        "SO": Quadrant("SO", "내부의 강점(S)을 활용하여 외부의 기회(O)를 적극적으로 포착하는 공격적 전략", s, o),
        "ST": Quadrant("ST", "내부의 강점(S)을 활용하여 외부의 위협(T)을 회피하거나 극복하는 방어적 전략", s, t),
        "WO": Quadrant("WO", "내부의 약점(W)을 보완하여 외부의 기회(O)를 활용하는 방향 전환 전략", w, o),
        "WT": Quadrant("WT", "내부의 약점(W)을 보완하고 외부의 위협(T)으로부터 생존하기 위한 철수 또는 방어 전략", w, t),
    }


def _dump_list(items) -> str:
    return json.dumps([i.model_dump() for i in items], ensure_ascii=False)


async def _evaluate_and_select(client: LlmClient, swot_json: str, quad: Quadrant, candidates: list, six: bool):
    """평가와 선정이다. 개수나 ID가 어긋나면 현재 앱처럼 그대로 진행하고 기록만 남긴다."""
    q, rec = quad.type, client.recorder
    rec.candidates[q] = [c.model_dump() for c in candidates]
    candidate_json = _dump_list(candidates)
    ids = {c.id for c in candidates}

    evaluated = await client.call(
        "evaluate", q, get_evaluate_six_prompt() if six else get_evaluate_prompt(), EvaluateResponse,
        {"swot_json": swot_json, "candidate_list": candidate_json},
    )
    rec.evaluations[q] = [e.model_dump() for e in evaluated.evaluations]
    if sorted(e.id for e in evaluated.evaluations) != sorted(ids):
        rec.issues.append(f"{q}: 평가의 ID가 후보와 다르다")

    selected = await client.call(
        "select", q, get_select_six_prompt() if six else get_selection_prompt(), FinalSelectResponse,
        {"swot_json": swot_json, "candidate_list": candidate_json,
         "evaluated_candidates": _dump_list(evaluated.evaluations)},
    )
    titles = {c.id: c.title for c in candidates}
    for s in selected.selections:
        if s.id not in ids:
            rec.issues.append(f"{q}: 선정한 ID {s.id}가 후보에 없다")
        elif s.title != titles[s.id]:
            rec.issues.append(f"{q}: 선정한 전략 {s.id}의 제목이 후보와 다르다")
    if len(selected.selections) != 2:
        rec.issues.append(f"{q}: 전략을 {len(selected.selections)}개 선정했다")
    return selected.selections


async def _run_quadrant(client: LlmClient, swot_json: str, quad: Quadrant, previous: list[str], start_id: int):
    """후보 생성(4개) → 평가 → 선정(2개)으로 이어지는 현재 앱의 흐름이다."""
    result = await client.call(
        "candidate", quad.type, get_candidate_prompt(), CandidateResponse,
        {"quadrant_type": quad.type, "current_guide": quad.desc, "factor_1": quad.factor_1,
         "factor_2": quad.factor_2, "previous_strategies": list(previous), "start_id": start_id},
    )
    if len(result.candidates) != 4:
        client.recorder.issues.append(f"{quad.type}: 후보를 {len(result.candidates)}개 만들었다")
    return await _evaluate_and_select(client, swot_json, quad, result.candidates, six=False)


async def _parallel(coroutines: dict) -> dict:
    """하나가 실패하면 나머지를 취소한다."""
    async with asyncio.TaskGroup() as group:
        tasks = {key: group.create_task(coro) for key, coro in coroutines.items()}
    return {key: task.result() for key, task in tasks.items()}


async def run_a(client: LlmClient, swot: SWOTResponse) -> dict[str, list[FinalSelectResult]]:
    swot_json, quads = swot.model_dump_json(ensure_ascii=False), build_quadrants(swot)
    selected, titles = {}, []
    for index, q in enumerate(QUADRANT_ORDER):
        selected[q] = await _run_quadrant(client, swot_json, quads[q], titles, 1 + index * 4)
        titles += [s.title for s in selected[q]]
    return selected


B_WAVES = (("SO", "WT"), ("ST", "WO"))


async def run_b(client: LlmClient, swot: SWOTResponse) -> dict[str, list[FinalSelectResult]]:
    swot_json, quads = swot.model_dump_json(ensure_ascii=False), build_quadrants(swot)
    selected, titles, start_id = {}, [], 1
    for wave in B_WAVES:
        jobs = {}
        for q in wave:
            jobs[q] = _run_quadrant(client, swot_json, quads[q], titles, start_id)
            start_id += 4
        results = await _parallel(jobs)
        selected.update(results)
        titles = titles + [s.title for q in wave for s in results[q]]
    return selected


def _bigrams(text: str) -> set[str]:
    chars = "".join(ch for ch in text if ch.isalnum())
    return {chars[i:i + 2] for i in range(len(chars) - 1)}


def title_overlap(a: str, b: str) -> float:
    x, y = _bigrams(a), _bigrams(b)
    return 2 * len(x & y) / (len(x) + len(y)) if x and y else float(a == b)


def find_direction_problems(directions: list[Direction]) -> list[str]:
    problems = []
    for q in QUADRANT_ORDER:
        count = sum(d.quadrant == q for d in directions)
        if count != DIRECTIONS_PER_QUADRANT:
            problems.append(f"{q} 방향이 {count}개다")
    for i, a in enumerate(directions):
        for b in directions[i + 1:]:
            if title_overlap(a.title, b.title) >= TITLE_OVERLAP_THRESHOLD:
                problems.append(f"방향이 겹친다: {a.quadrant} '{a.title}' / {b.quadrant} '{b.title}'")
    return problems


async def _get_directions(client: LlmClient, swot_json: str, model: ModelSpec) -> list[Direction] | None:
    """검사에 실패하면 한 번만 다시 호출한다. 다시 실패하면 None을 반환한다."""
    rec = client.recorder
    for attempt in range(2):
        result = await client.call(
            "direction", None, get_direction_prompt(), DirectionResponse, {"swot_json": swot_json}, model
        )
        rec.directions.append([d.model_dump() for d in result.directions])
        problems = find_direction_problems(result.directions)
        if not problems:
            return result.directions
        rec.issues += [f"방향 검사 실패({attempt + 1}회): {p}" for p in problems]
        if attempt == 0:
            rec.direction_retries += 1
    return None


async def _run_directed_quadrant(client: LlmClient, swot_json: str, quad: Quadrant, directions: list, start_id: int):
    rec = client.recorder
    given = [
        {"id": start_id + i, "title": d.title, "target": d.target, "area": d.area, "evidence": d.evidence}
        for i, d in enumerate(directions)
    ]
    result = await client.call(
        "candidate", quad.type, get_concretize_prompt(), CandidateResponse,
        {"quadrant_type": quad.type, "current_guide": quad.desc, "factor_1": quad.factor_1,
         "factor_2": quad.factor_2, "directions": json.dumps(given, ensure_ascii=False)},
    )
    candidates = result.candidates
    if len(candidates) != len(given):
        rec.issues.append(f"{quad.type}: 방향 {len(given)}개로 후보를 {len(candidates)}개 만들었다")
    # ID와 제목은 코드가 정한다. LLM이 바꾸면 방향을 나눈 의미가 없어지므로 원래 값으로 되돌리고 기록한다
    for candidate, direction in zip(candidates, given):
        if candidate.title != direction["title"]:
            rec.issues.append(f"{quad.type}: 후보가 방향 {direction['id']}의 제목을 바꿨다: '{candidate.title}'")
        candidate.id, candidate.title = direction["id"], direction["title"]
    return await _evaluate_and_select(client, swot_json, quad, candidates[:len(given)], six=True)


async def run_c(client: LlmClient, swot: SWOTResponse, model: ModelSpec = BASE_MODEL):
    swot_json, quads = swot.model_dump_json(ensure_ascii=False), build_quadrants(swot)
    directions = await _get_directions(client, swot_json, model)
    if directions is None:
        client.recorder.fell_back_to_a = True
        return await run_a(client, swot)
    return await _parallel({
        q: _run_directed_quadrant(
            client, swot_json, quads[q], [d for d in directions if d.quadrant == q],
            1 + index * DIRECTIONS_PER_QUADRANT,
        )
        for index, q in enumerate(QUADRANT_ORDER)
    })


async def run_structure(client: LlmClient, swot: SWOTResponse, structure: str, direction_model: ModelSpec = BASE_MODEL):
    """최종 전략을 SO, ST, WO, WT 순으로 이어 1부터 ID를 다시 매긴 목록으로 반환한다."""
    if structure == "A":
        selected = await run_a(client, swot)
    elif structure == "B":
        selected = await run_b(client, swot)
    elif structure in ("C", "D"):
        selected = await run_c(client, swot, direction_model)
    else:
        raise ValueError(f"없는 구조다: {structure}")
    final = [{"quadrant": q, **s.model_dump()} for q in QUADRANT_ORDER for s in selected[q]]
    for i, item in enumerate(final, start=1):
        item["id"] = i
    return final
