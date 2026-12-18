"""요청 본문 크기 상한을 적용하는 ASGI 미들웨어다.

FastAPI는 본문이 있는 API에서 서명 검증 의존성보다 먼저 본문을 전부 읽는다.
그래서 서명 검증 안에서 크기를 확인하면 이미 본문을 메모리에 읽은 뒤이므로, 본문을 읽는 지점에서 상한을 적용한다.

- Content-Length가 상한을 넘으면 본문을 읽지 않고 413으로 거부한다
- Content-Length가 없으면(나눠 보내는 본문) 읽은 바이트를 누적하다가 상한을 넘는 순간 413으로 거부한다
"""

from app.core import internal_api
from app.core.errors import ApiException, ErrorCode
from app.core.logger import logger

class BodySizeLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        max_bytes = internal_api.get_max_body_bytes()
        declared = _content_length(scope)
        received = 0

        async def limited_receive():
            nonlocal received
            if declared is not None and declared > max_bytes:
                raise _too_large(scope)
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_bytes:
                    raise _too_large(scope)
            return message

        await self.app(scope, limited_receive, send)


def _content_length(scope) -> int | None:
    for name, value in scope.get("headers", []):
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


def _too_large(scope) -> ApiException:
    # 본문은 기록하지 않고 거부 사유와 경로만 기록한다.
    logger.warning(f"서버 간 요청을 거부한다: reason=TOO_LARGE, path={scope.get('path')}")
    return ApiException(ErrorCode.INTERNAL_BODY_TOO_LARGE)
