import os
from dotenv import load_dotenv

from langchain_openai import ChatOpenAI
from langchain_core.runnables import Runnable

from app.core.llm_usage import LLM_MODEL, UsageCallbackHandler

# 환경변수 로드
load_dotenv()

# API 키 검증
if not os.getenv("OPENAI_API_KEY"):
    raise ValueError("OPENAI_API_KEY가 설정되지 않았습니다. .env 파일을 확인하세요.")

# HTTP 시도 1회의 제한 시간이다. 측정한 호출 792회 중 가장 긴 것이 11.0초여서 여유를 두고 정했다.
# 라이브러리가 최대 2번 더 시도하므로 호출 1회는 최대 약 90초 걸릴 수 있다
LLM_TIMEOUT_S = 30.0


def create_chat_model(**options) -> ChatOpenAI:
    return ChatOpenAI(
        model=LLM_MODEL,
        reasoning_effort="none",
        temperature=0.3,
        timeout=LLM_TIMEOUT_S,
        max_retries=2,
        callbacks=[UsageCallbackHandler()],
        **options,
    )


# LLM 인스턴스
chat_model = create_chat_model()

# Pydantic 구조화 출력 체인
def build_structured_chain(
    llm: ChatOpenAI,
    prompt,
    output_schema,
) -> Runnable:
    structured_llm = llm.with_structured_output(output_schema)
    return prompt | structured_llm
