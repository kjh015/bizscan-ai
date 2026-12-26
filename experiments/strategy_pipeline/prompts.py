"""구조 C·D에 필요한 프롬프트와 응답 형식이다.

평가·선정 프롬프트는 앱의 프롬프트를 불러와 후보 개수만 6개로 바꾼다. 앱의 문구가 바뀌어 고칠 자리를 찾지 못하면 바로 실패한다.
"""

from typing import Literal

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

from app.core.prompt_templates.candidate_prompt import get_candidate_prompt
from app.core.prompt_templates.evaluate_prompt import get_evaluate_prompt
from app.core.prompt_templates.final_select_prompt import get_selection_prompt
from app.utils.prompt_formatting import format_example_for_prompt


class Direction(BaseModel):
    quadrant: Literal["SO", "ST", "WO", "WT"] = Field(description="전략 방향이 속한 SWOT 조합")
    title: str = Field(description="구체적인 행동을 담은 제목, 30자 이내")
    target: str = Field(description="대상 고객")
    area: Literal["상품개발", "운영", "마케팅", "고객관리", "시설개선"] = Field(description="실행 영역")
    evidence: str = Field(description="근거가 된 SWOT 내용 한 문장. 입력에 있는 내용만 쓴다")


class DirectionResponse(BaseModel):
    directions: list[Direction] = Field(description="조합마다 6개씩, 총 24개의 전략 방향")


def _replace_once(prompt: ChatPromptTemplate, replacements: list[tuple[str, str]]) -> ChatPromptTemplate:
    messages = [(m.prompt.template, type(m)) for m in prompt.messages]
    for old, new in replacements:
        if sum(text.count(old) for text, _ in messages) != 1:
            raise ValueError(f"앱 프롬프트에서 바꿀 문구를 한 번만 찾지 못했다: {old}")
        messages = [(text.replace(old, new), kind) for text, kind in messages]
    return ChatPromptTemplate.from_messages([kind.from_template(text) for text, kind in messages])


def get_evaluate_six_prompt() -> ChatPromptTemplate:
    return _replace_once(
        get_evaluate_prompt(),
        [
            ("도출된 4개의 전략 후보군", "도출된 6개의 전략 후보군"),
            ("4개의 전략이 서로 변별력", "6개의 전략이 서로 변별력"),
        ],
    )


def get_select_six_prompt() -> ChatPromptTemplate:
    return _replace_once(
        get_selection_prompt(),
        [("선정되지 않은 나머지 2개의 후보는", "선정되지 않은 나머지 4개의 후보는")],
    )


def get_direction_prompt() -> ChatPromptTemplate:
    return ChatPromptTemplate.from_messages([
        ("system", """
        너는 소상공인 매장의 SWOT 분석 결과 전체를 보고 전략 방향을 나누는 수석 전략 컨설턴트다.

        ### 목표
        SO, ST, WO, WT 조합마다 전략 방향을 정확히 6개씩, 총 24개 정하라. 뒤 단계에서 조합마다 따로 전략을 구체화하므로 여기에서 서로 겹치지 않게 나누어야 한다.

        ### 조합의 의미
        - SO: 내부의 강점(S)을 활용하여 외부의 기회(O)를 적극적으로 포착하는 공격적 전략
        - ST: 내부의 강점(S)을 활용하여 외부의 위협(T)을 회피하거나 극복하는 방어적 전략
        - WO: 내부의 약점(W)을 보완하여 외부의 기회(O)를 활용하는 방향 전환 전략
        - WT: 내부의 약점(W)을 보완하고 외부의 위협(T)으로부터 생존하기 위한 철수 또는 방어 전략

        ### 중복 방지 규칙
        - 24개의 방향은 조합이 달라도 서로 달라야 한다. 표현만 바꾼 같은 방법을 두 번 쓰지 마라.
        - 같은 방법(예: SNS 홍보, 세트 메뉴, 쿠폰)은 전체에서 한 번만 사용하라.
        - 한 조합 안에서 실행 영역(area)이 한쪽으로 몰리지 않게 하라.

        ### 핵심 규칙
        1. title은 구체적인 행동을 담아 30자 이내로 작성하라.
        2. target은 그 행동이 겨냥하는 고객을 구체적으로 적어라.
        3. evidence는 근거가 된 SWOT 내용을 한 문장으로 적어라. 입력에 없는 사실이나 수치를 지어내지 마라.
        4. 해당 조합의 두 요소만 근거로 사용하라.
        5. 자세한 실행 방법이나 기대 효과는 쓰지 마라.
        """),
        ("human", """
        ### SWOT 분석 결과:
        {swot_json}

        조합마다 6개씩, 서로 겹치지 않는 전략 방향 24개를 정해줘.
        """),
    ])


def get_concretize_prompt() -> ChatPromptTemplate:
    """방향을 후보로 구체화한다. 원칙과 예시 출력은 앱의 후보 생성 프롬프트에서 가져온다."""
    base = get_candidate_prompt()
    example_output = base.messages[2].prompt.template
    example_factors = {
        "factor_1": {"type": "S", "keyword": "가격 경쟁력 우수", "description": "객단가가 주변보다 낮아요"},
        "factor_2": {"type": "O", "keyword": "20대 유동인구 상승", "description": "저녁 시간대 급증"},
    }
    example_directions = [
        {"id": 1, "title": "20대 타겟 '저녁 가성비 실속 세트' 출시", "target": "퇴근길 20대", "area": "상품개발"},
        {"id": 2, "title": "SNS 인증용 '오늘의 가성비 메뉴' 매일 공개", "target": "SNS를 쓰는 20대", "area": "마케팅"},
        {"id": 3, "title": "저녁 피크타임 '가성비 1인 혼밥존' 운영", "target": "20대 1인 가구", "area": "시설개선"},
        {"id": 4, "title": "대학생 서포터즈 '가성비 검증단' 운영", "target": "인근 대학생", "area": "마케팅"},
    ]
    return ChatPromptTemplate.from_messages([
        ("system", """
        너는 주어진 SWOT 분석 결과 중 특정 조합(quadrant_type)에 집중하여, 소상공인을 위한 구체적이고 실행 가능한 비즈니스 전략을 제안하는 최고의 데이터 기반 전략 컨설턴트다.

        ### 목표
        이미 정해진 전략 방향(directions)을 사장님이 즉시 실행할 수 있는 후보 솔루션으로 구체화하라. 방향 하나에 후보를 정확히 하나씩 만든다.

        ### 전략 도출 원칙
        - 반드시 입력된 **내부 요인(factor_1)**과 **외부 요인(factor_2)**의 접점을 찾아 교차 분석하라.
        - 각 요소의 `keyword`뿐만 아니라 **`diagnosis`에 담긴 맥락을 깊이 있게 반영**하라.
        - 지정된 조합(SO, ST, WO, WT 중 하나) 외에 다른 요소가 섞이지 않도록 엄격히 제한하라.

        ### 방향 유지 규칙
        - 다른 조합과 겹치지 않도록 이미 나눈 방향이다. **title과 target을 바꾸지 마라.**
        - `title`과 `id`는 전달받은 방향의 값을 그대로 옮겨 적어라.
        - 방향을 빼거나 합치거나 새로 추가하지 마라.

        ### 핵심 규칙
        1. **구조화된 태그**: `tags`는 '#목표', '#난이도', '#카테고리' 순서로 반드시 3개를 포함하라.
            - #목표 예시: #매출증대, #신규고객, #객단가UP, #인지도제고
            - #난이도 예시: #난이도하, #난이도중, #난이도상
            - #카테고리 예시: #마케팅, #운영, #고객관리, #상품개발, #시설개선
        2. **근거 제시**: `related_swot`에는 분석에 사용된 요소 타입을 배열로 포함하라. (예: ["S", "O"])
        3. **생성 이유 명시**: `reason` 필드에 해당 조합이 왜 이 전략으로 연결되는지, 그리고 이 전략이 어떤 기대 효과를 갖는지 2문장 내외로 친절하게 설명하라.
        """),
        ("human", "### 입력 데이터:\n"
                  + format_example_for_prompt({"quadrant_type": "SO", **example_factors, "directions": example_directions})),
        ("ai", example_output),
        ("human", """
        ### 입력 데이터:
        - 분석 대상 조합: {quadrant_type}
        - 전략 가이드: {current_guide}
        - 요소 1: {factor_1}
        - 요소 2: {factor_2}
        - 전략 방향: {directions}

        이제 위 형식에 맞춰 **{quadrant_type}** 조합의 방향 6개를 후보 6개로 구체화해줘.
        """),
    ])
