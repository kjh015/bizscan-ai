import asyncio
import json
import os
from typing import Callable

from langchain_core.exceptions import OutputParserException
from langchain_core.runnables import Runnable
from pydantic import BaseModel, HttpUrl, ValidationError

from app.core.logger import logger
from app.schemas.common_schema import CallbackResponse
from app.schemas.swot_schema import SWOTResponse
from app.schemas.action_plan_schema import (
    ActionDetailResponse, ActionPlan, CandidateResponse, EvaluateResponse, FinalSelectResponse, FinalSelectResult,
)
from app.schemas.analysis_schema import ActionPlanCallbackResponse, FinalSelectCallbackResponse
from app.core.chains import action_detail_chain, candidate_chain, evaluate_chain, final_select_chain
from app.utils.http_utils import send_callback

# 최종 전략은 처리 순서와 관계없이 항상 이 순서로 보낸다
QUADRANT_ORDER = ("SO", "ST", "WO", "WT")
CANDIDATES_PER_QUADRANT = 4
SELECTIONS_PER_QUADRANT = 2

# 한 차례에 묶은 조합은 병렬로 처리하고, 선정한 전략의 제목을 다음 차례에 전달해 중복을 막는다.
# paired는 SWOT 요소를 공유하지 않는 조합끼리 묶어 서로의 제목을 몰라도 겹칠 가능성을 줄인다.
# sequential은 이전 방식이다. 문제가 생기면 ACTION_PLAN_MODE로 되돌릴 수 있다
WAVES = {
    "paired": (("SO", "WT"), ("ST", "WO")),
    "sequential": (("SO",), ("ST",), ("WO",), ("WT",)),
}
DEFAULT_MODE = "paired"


class InvalidLlmResponseError(Exception):
    """다시 호출해도 LLM 응답의 개수나 ID가 맞지 않을 때 던진다"""


def get_waves() -> tuple[tuple[str, ...], ...]:
    """ACTION_PLAN_MODE에 맞는 처리 순서를 반환한다. 모르는 값이면 RuntimeError를 던진다"""
    mode = os.getenv("ACTION_PLAN_MODE", "").strip() or DEFAULT_MODE
    if mode not in WAVES:
        raise RuntimeError(f"ACTION_PLAN_MODE는 {', '.join(WAVES)} 중 하나여야 한다: {mode}")
    return WAVES[mode]


async def _invoke_checked(chain: Runnable, inputs: dict, get_ids: Callable[[BaseModel], list[int]],
                          is_valid: Callable[[list[int]], bool], label: str):
    """응답의 개수와 ID가 맞지 않거나 형식이 틀리면 한 번만 다시 호출한다. 또 틀리면 예외를 던진다"""
    for attempt in (1, 2):
        try:
            response = await chain.ainvoke(inputs)
        except (ValidationError, OutputParserException) as e:
            problem = f"형식 오류({type(e).__name__})"
        else:
            if response is None:
                problem = "빈 응답"
            else:
                ids = get_ids(response)
                if is_valid(ids):
                    return response
                problem = f"ID {ids}"
        logger.warning(f"[{label}] LLM 응답이 올바르지 않다({attempt}회): {problem}")
    raise InvalidLlmResponseError(f"[{label}] LLM 응답이 두 번 연속 올바르지 않다: {problem}")


async def _parallel(coroutines: dict) -> dict:
    """모두 병렬로 실행한다. 하나가 실패하면 나머지를 취소한다"""
    async with asyncio.TaskGroup() as group:
        tasks = {key: group.create_task(coroutine) for key, coroutine in coroutines.items()}
    return {key: task.result() for key, task in tasks.items()}


def _dump_list(items: list) -> str:
    return json.dumps([item.model_dump() for item in items], ensure_ascii=False)


async def _select_strategies(quad: dict, swot_json_str: str, previous_titles: list[str], start_id: int) -> list[FinalSelectResult]:
    """SWOT 조합 하나의 후보 생성 → 평가 → 선정을 차례로 실행한다"""
    q_type = quad["type"]
    candidate_ids = list(range(start_id, start_id + CANDIDATES_PER_QUADRANT))

    # --- 1단계: 전략 후보 생성 ---
    logger.info(f"--- [{q_type}] 1단계: 후보군 생성 시작 ---")
    candidates_res: CandidateResponse = await _invoke_checked(
        candidate_chain,
        {
            "quadrant_type": q_type,
            "current_guide": quad["desc"],
            "factor_1": json.dumps(quad["f1"].model_dump(), ensure_ascii=False),
            "factor_2": json.dumps(quad["f2"].model_dump(), ensure_ascii=False),
            "previous_strategies": previous_titles,
            "start_id": start_id
        },
        lambda res: [c.id for c in res.candidates],
        lambda ids: sorted(ids) == candidate_ids,
        f"{q_type} 후보 생성",
    )
    logger.debug(f"Candidate Chain 결과: {candidates_res.model_dump_json(indent=4, ensure_ascii=False)}")
    candidate_list_json = _dump_list(candidates_res.candidates)

    # --- 2단계: 후보군 평가 ---
    logger.info(f"--- [{q_type}] 2단계: 후보군 평가 시작 ---")
    evaluate_res: EvaluateResponse = await _invoke_checked(
        evaluate_chain,
        {
            "swot_json": swot_json_str,
            "candidate_list": candidate_list_json
        },
        lambda res: [e.id for e in res.evaluations],
        lambda ids: sorted(ids) == candidate_ids,
        f"{q_type} 평가",
    )
    logger.debug(f"Evaluation Chain 결과: {evaluate_res.model_dump_json(indent=4, ensure_ascii=False)}")

    # --- 3단계: 최종 전략 선정 ---
    logger.info(f"--- [{q_type}] 3단계: 핵심 전략 선정 시작 ---")
    final_select_res: FinalSelectResponse = await _invoke_checked(
        final_select_chain,
        {
            "swot_json": swot_json_str,
            "candidate_list": candidate_list_json,
            "evaluated_candidates": _dump_list(evaluate_res.evaluations)
        },
        lambda res: [s.id for s in res.selections],
        lambda ids: len(ids) == len(set(ids)) == SELECTIONS_PER_QUADRANT and set(ids) <= set(candidate_ids),
        f"{q_type} 선정",
    )
    logger.debug(f"Final Select Chain 결과: {final_select_res.model_dump_json(indent=4, ensure_ascii=False)}")
    return final_select_res.selections


async def _create_detail(selection: FinalSelectResult, swot_json_str: str) -> ActionPlan:
    """전략 하나의 세부 실행 계획을 만든다"""
    response: ActionDetailResponse = await _invoke_checked(
        action_detail_chain,
        {
            "swot_json": swot_json_str,
            "final_selected_strategies": _dump_list([selection])
        },
        lambda res: [p.id for p in res.plans],
        lambda ids: ids == [selection.id],
        f"전략 {selection.id} 세부 계획",
    )
    return response.plans[0]


async def create_action_plan(swot_data: SWOTResponse, action_plan_callback_url: HttpUrl, action_detail_callback_url: HttpUrl, fail_callback_url: HttpUrl,request_id: str):
    """
    SWOT 조합(SO, ST, WO, WT)마다 후보 생성 → 평가 → 선정으로 전략을 2개씩 뽑고, 뽑은 8개의 세부 실행 계획을 만든다.

    조합은 get_waves()가 정한 차례대로 처리하고, 같은 차례의 조합과 세부 실행 계획은 병렬로 처리한다.
    """
    swot_json_str = swot_data.model_dump_json(ensure_ascii=False)

    # 4가지 조합 정의
    quadrants = {quad["type"]: quad for quad in [
        {"type": "SO", "desc": "내부의 강점(S)을 활용하여 외부의 기회(O)를 적극적으로 포착하는 공격적 전략", "f1": swot_data.strengths, "f2": swot_data.opportunities},
        {"type": "ST", "desc": "내부의 강점(S)을 활용하여 외부의 위협(T)을 회피하거나 극복하는 방어적 전략", "f1": swot_data.strengths, "f2": swot_data.threats},
        {"type": "WO", "desc": "내부의 약점(W)을 보완하여 외부의 기회(O)를 활용하는 방향 전환 전략", "f1": swot_data.weaknesses, "f2": swot_data.opportunities},
        {"type": "WT", "desc": "내부의 약점(W)을 보완하고 외부의 위협(T)으로부터 생존하기 위한 철수 또는 방어 전략", "f1": swot_data.weaknesses, "f2": swot_data.threats}
    ]}

    selected: dict[str, list[FinalSelectResult]] = {}  # 조합별로 선정한 전략
    accumulated_titles: list[str] = []  # 중복 방지를 위한 전략 제목 저장소
    current_start_id = 1 # 전략 구분 용 ID

    try:
        for wave in get_waves():
            jobs = {}
            for q_type in wave:
                jobs[q_type] = _select_strategies(quadrants[q_type], swot_json_str, list(accumulated_titles), current_start_id)
                current_start_id += CANDIDATES_PER_QUADRANT
            results = await _parallel(jobs)
            selected.update(results)
            accumulated_titles += [selection.title for q_type in wave for selection in results[q_type]]

        # 백엔드 서버로 보내는 순서와 ID는 처리 순서와 관계없이 같다
        all_final_selections = [selection for q_type in QUADRANT_ORDER for selection in selected[q_type]]
        for i, selection in enumerate(all_final_selections, start=1):
            selection.id = i
        
        # --- 중간 콜백 전송 (선정 결과 알림) ---
        logger.info("--- 모든 전략 선정 완료: ACTION_DETAIL_PROCESSING 콜백 전송 ---")
        payload = CallbackResponse(
            request_id=request_id,
            status="ACTION_DETAIL_PROCESSING",
            result=FinalSelectCallbackResponse(final_select=FinalSelectResponse(selections=all_final_selections))
        )
        await send_callback(action_plan_callback_url, payload)
        logger.info("ACTION_DETAIL_PROCESSING 콜백 전송 완료")

        # --- [마지막 단계] 실행 계획 수립 (병렬 처리) ---
        logger.info("--- 마지막 단계: 실행 계획 병렬 수립 시작 ---")
        details = await _parallel({s.id: _create_detail(s, swot_json_str) for s in all_final_selections})
        all_action_details = [details[s.id] for s in all_final_selections]
        
        log_data = [plan.model_dump() for plan in all_action_details]
        logger.debug(
            f"ActionDetail 최종 결과물:\n"
            f"{json.dumps(log_data, indent=4, ensure_ascii=False)}"
        )

        # --- 모든 루프 종료 후 최종 COMPLETED 콜백 전송 ---
        payload = CallbackResponse(
            request_id=request_id,
            status="COMPLETED",
            result = ActionPlanCallbackResponse(
                action_plan=ActionDetailResponse(plans=all_action_details) # 필드명을 plans로 변경
            )
        )
        await send_callback(action_detail_callback_url, payload)
        logger.info("전체 프로세스 완료 및 최종 콜백 전송 완료")
        
    
    except Exception as e:
        # 에러 발생 시 로그를 남기고 백엔드 서버에 알림
        logger.error(f"작업 중 에러 발생: {str(e)}", exc_info=True)
        
        payload = CallbackResponse(
            isSuccess=False,
            code="AI_ERROR_500",
            message="실행 전략 생성 중 오류가 발생했습니다.",
            request_id=request_id,
            status="FAILED"
        )
        await send_callback(fail_callback_url, payload)
        logger.info("에러 콜백 전송 완료")
