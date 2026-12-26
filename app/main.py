from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
import httpx
from contextlib import asynccontextmanager
from app.utils.client_manager import HttpClientManager
from app.core import internal_api
from app.core.body_limit import BodySizeLimitMiddleware
from app.core.errors import register_exception_handlers
from app.routers import health_router, analysis_router, vector_router
from app.services.action_plan_service import get_waves
from app.services.vector_service import vector_service


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 서명 키나 콜백 주소 허용 목록이 없으면 서명 없는 요청을 받게 되므로 여기서 기동을 멈춘다
    internal_api.validate_settings()
    # 실행 전략 처리 방식이 잘못 적혀 있으면 분석이 들어온 뒤가 아니라 기동할 때 실패한다
    get_waves()

    # [Startup] 앱이 켜질 때 클라이언트 생성
    await HttpClientManager.start()
    try:
        await vector_service.start()

        yield  # 앱이 실행되는 동안 유지
    finally:
        # [Shutdown] 앱이 꺼질 때 클라이언트 종료
        await vector_service.stop()
        await HttpClientManager.stop()



# FastAPI 앱 생성
app = FastAPI(
    title="Bizscan AI API",
    description="Bizscan AI API 입니다.",
    version="0.1.0",
    lifespan=lifespan
)

# CORS 설정
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 서명 검증보다 먼저 본문을 읽으므로 본문 크기 상한을 여기서 적용한다
app.add_middleware(BodySizeLimitMiddleware)

# 라우터 등록
app.include_router(health_router.router)
app.include_router(analysis_router.router)
app.include_router(vector_router.router)

# 에러 응답(에러 코드·422·500) 처리기를 등록한다
register_exception_handlers(app)
