from fastapi import APIRouter, Depends, BackgroundTasks
from sqlalchemy.orm import Session
from typing import Dict, Any

from app.schemas.analysis_schema import AnalysisStoreRequest
from app.schemas.common_schema import CommonResponse
from app.services.analysis_service import run_analysis_flow
from app.utils.signing import verify_internal_signature

# Spring이 서명한 요청만 받는다. 서명은 본문 검증보다 먼저 확인하므로, 서명 없는 요청은 본문이 틀려도 401이다
router = APIRouter(
    prefix="/api/analysis",
    tags=["Analysis"],
    dependencies=[Depends(verify_internal_signature)],
)
    
@router.post("")
async def analysis_store(
    request_data: AnalysisStoreRequest,
    background_tasks: BackgroundTasks,
):
    
    
    background_tasks.add_task(run_analysis_flow, request_data)
    
    # SpringBoot에는 요청을 받았음을 즉시 응답
    return CommonResponse(result=None)


