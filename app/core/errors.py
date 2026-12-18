"""공통 에러 응답과 에러 코드를 정의한다.

응답 형식은 성공 응답과 같은 CommonResponse다(isSuccess, code, message, result).
서버 간 요청 서명 관련 코드는 백엔드 서버(ErrorCode)와 같은 코드·메시지를 사용해 두 서버 로그를 같은 이름으로 확인한다.
"""

from enum import Enum

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.logger import logger
from app.schemas.common_schema import CommonResponse

# 콜백 주소 허용 목록 검사가 실패했을 때의 Pydantic 오류 type이다(analysis_schema가 사용한다)
CALLBACK_ORIGIN_ERROR_TYPE = "callback_origin_not_allowed"


class ErrorCode(Enum):
    INTERNAL_SIGNATURE_MISSING = (401, "INTERNAL401_1", "서버 간 요청 서명이 없습니다.")
    INTERNAL_SIGNATURE_EXPIRED = (401, "INTERNAL401_2", "서버 간 요청의 서명 시각이 허용 범위를 벗어났습니다.")
    INTERNAL_SIGNATURE_INVALID = (401, "INTERNAL401_3", "서버 간 요청 서명이 맞지 않습니다.")
    INTERNAL_SIGNATURE_REPLAYED = (401, "INTERNAL401_4", "이미 처리한 서버 간 요청입니다.")
    INTERNAL_BODY_TOO_LARGE = (413, "INTERNAL413_1", "서버 간 요청 본문이 허용 크기를 넘었습니다.")
    CALLBACK_ORIGIN_NOT_ALLOWED = (422, "INTERNAL422_1", "허용하지 않은 콜백 주소입니다.")
    INVALID_REQUEST_BODY = (422, "COMMON422_1", "요청 본문이 올바르지 않습니다.")
    INTERNAL_SERVER_ERROR = (500, "COMMON500_1", "예기치 않은 서버 에러가 발생했습니다.")

    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message


class ApiException(HTTPException):
    """에러 코드를 담는 HTTPException이다.
    HTTPException을 상속하므로 FastAPI가 본문을 읽다 발생한 경우에도 400으로 바꾸지 않고 그대로 전달한다"""

    def __init__(self, error: ErrorCode):
        super().__init__(status_code=error.status, detail=error.message)
        self.error = error


def _response(status: int, code: str, message: str, result=None) -> JSONResponse:
    body = CommonResponse(isSuccess=False, code=code, message=message, result=result)
    return JSONResponse(status_code=status, content=body.model_dump())


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        if isinstance(exc, ApiException):
            return _response(exc.status_code, exc.error.code, exc.error.message)
        # 에러 코드를 지정하지 않은 HTTPException은 상태 코드로 코드를 만든다
        return _response(exc.status_code, f"COMMON{exc.status_code}", exc.detail)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        errors = exc.errors()
        # 입력값은 반환하지 않고 잘못된 필드 위치만 반환한다(입력값에 요청 본문이 그대로 담긴다)
        fields = [".".join(str(part) for part in error["loc"]) for error in errors]
        if any(error["type"] == CALLBACK_ORIGIN_ERROR_TYPE for error in errors):
            error_code = ErrorCode.CALLBACK_ORIGIN_NOT_ALLOWED
        else:
            error_code = ErrorCode.INVALID_REQUEST_BODY
        logger.warning(f"요청 본문 검증 실패: code={error_code.code}, path={request.url.path}, fields={fields}")
        return _response(error_code.status, error_code.code, error_code.message, fields)

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        # 예외 내용은 서버 로그에만 기록하고 응답에는 고정 메시지만 반환한다
        logger.exception(f"처리하지 못한 예외: path={request.url.path}")
        error = ErrorCode.INTERNAL_SERVER_ERROR
        return _response(error.status, error.code, error.message)
