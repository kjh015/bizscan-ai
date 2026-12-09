"""Spring 서버와 주고받는 요청의 서명을 만들고 확인한다. Spring의 InternalApiSigner와 같은 규격이다.

    X-Bizscan-Timestamp: <epoch seconds>
    X-Bizscan-Nonce: <16바이트 난수, 소문자 16진수 32자>
    X-Bizscan-Signature: v1=<hex(HMAC-SHA256(secret, canonical))>

    canonical = timestamp \\n nonce \\n METHOD \\n path \\n 정렬한 query \\n hex(SHA-256(본문 바이트))

nonce는 요청마다 새로 만든다. 받는 쪽은 처리한 nonce를 기억해 같은 nonce가 다시 오면 재전송으로 거부한다.
서명에 nonce가 들어가므로 가로챈 요청의 nonce만 바꿔 다시 보낼 수 없고,
같은 초에 같은 본문을 보낸 정당한 두 요청은 nonce가 달라 둘 다 받는다.
메서드와 경로를 서명에 넣어 한 엔드포인트의 서명을 다른 엔드포인트에 재사용하지 못하게 한다.
경로와 query는 전송된 그대로(인코딩된 채) 사용한다. query는 이름·값을 디코딩한 뒤 RFC 3986 규칙으로 다시 인코딩해
정렬하므로, 공백을 +나 %20 중 무엇으로 보내든 같은 문자열이 된다.
본문은 실제로 보내는 바이트로 해시한다. 그래서 httpx의 json= 대신 직렬화한 바이트를 content=로 보낸다.
"""

import hashlib
import hmac
import re
import secrets
import time
from collections import OrderedDict
from urllib.parse import quote, unquote_plus

import httpx
from fastapi import Request

from app.core import internal_api
from app.core.errors import ApiException, ErrorCode
from app.core.logger import logger

TIMESTAMP_HEADER = "X-Bizscan-Timestamp"
NONCE_HEADER = "X-Bizscan-Nonce"
SIGNATURE_HEADER = "X-Bizscan-Signature"
VERSION_PREFIX = "v1="

# 길이를 제한해 재전송 기록이 커지지 않게 한다
NONCE_PATTERN = re.compile(r"[0-9a-f]{32}")
NONCE_BYTES = 16

# 서명 시각이 지금과 이만큼 넘게 차이 나면 거부한다
ALLOWED_CLOCK_SKEW_S = 300
# 처리한 nonce를 이 시간 동안 기억해 같은 요청이 다시 오면 거부한다. 허용 시각 범위(앞뒤 합)를 포함하도록 설정한다
REPLAY_TTL_S = 600


def _now() -> int:
    return int(time.time())


def new_nonce() -> str:
    """새 nonce를 만든다(16바이트 난수, 소문자 16진수 32자)"""
    return secrets.token_hex(NONCE_BYTES)


def is_valid_nonce(nonce: str | None) -> bool:
    return nonce is not None and NONCE_PATTERN.fullmatch(nonce) is not None


def canonical_query(raw_query: str | None) -> str:
    if not raw_query:
        return ""
    pairs = []
    for part in raw_query.split("&"):
        if not part:
            continue
        name, _, value = part.partition("=")
        pairs.append((_reencode(name), _reencode(value)))
    pairs.sort()
    return "&".join(f"{name}={value}" for name, value in pairs)


def _reencode(encoded: str) -> str:
    return quote(unquote_plus(encoded, errors="strict"), safe="-._~")


def canonical(
    timestamp: int, nonce: str, method: str, raw_path: str, raw_query: str | None, body: bytes
) -> str:
    return "\n".join(
        [
            str(timestamp),
            nonce,
            method.upper(),
            raw_path,
            canonical_query(raw_query),
            hashlib.sha256(body).hexdigest(),
        ]
    )


def sign(
    secret: bytes,
    timestamp: int,
    nonce: str,
    method: str,
    raw_path: str,
    raw_query: str | None,
    body: bytes,
) -> str:
    data = canonical(timestamp, nonce, method, raw_path, raw_query, body).encode("utf-8")
    return VERSION_PREFIX + hmac.new(secret, data, hashlib.sha256).hexdigest()


def sign_request(request: httpx.Request) -> None:
    """보내기 직전의 httpx 요청에 서명 헤더를 추가한다. 재시도할 때마다 다시 호출해 새 시각·nonce로 서명한다"""
    timestamp = _now()
    nonce = new_nonce()
    raw_path, _, raw_query = request.url.raw_path.decode("ascii").partition("?")
    request.headers[TIMESTAMP_HEADER] = str(timestamp)
    request.headers[NONCE_HEADER] = nonce
    request.headers[SIGNATURE_HEADER] = sign(
        internal_api.get_secret(), timestamp, nonce, request.method, raw_path, raw_query, request.content
    )


class ReplayGuard:
    """처리한 nonce를 기억한다. 이 프로세스 안에서만 기억하므로, 워커를 여러 개 실행하면 워커마다 따로 기억한다"""

    def __init__(self, ttl_s: int = REPLAY_TTL_S):
        self._ttl_s = ttl_s
        # nonce → 만료 시각. 넣은 순서가 곧 만료 순서다
        self._seen: OrderedDict[str, float] = OrderedDict()

    def mark_first_use(self, nonce: str, now: float | None = None) -> bool:
        """처음 받은 nonce면 기록하고 True를, 이미 처리한 nonce면 False를 반환한다"""
        now = time.monotonic() if now is None else now
        # 기억 시간이 모두 같아 앞쪽 기록부터 만료되므로, 앞에서부터 만료된 것만 지운다.
        # 전체를 훑으면 기록이 쌓일수록 요청마다 느려지고 그동안 이벤트 루프가 멈춘다
        while self._seen:
            oldest_expires = next(iter(self._seen.values()))
            if oldest_expires > now:
                break
            self._seen.popitem(last=False)
        if nonce in self._seen:
            return False
        self._seen[nonce] = now + self._ttl_s
        return True


replay_guard = ReplayGuard()


def _reject(request: Request, reason: str, error: ErrorCode) -> ApiException:
    # 서명값·nonce·본문은 남기지 않고 거부 사유와 경로만 남긴다
    logger.warning(f"서버 간 요청을 거부한다: reason={reason}, path={request.url.path}")
    return ApiException(error)


async def verify_internal_signature(request: Request) -> None:
    """Spring이 서명한 요청만 통과시키는 FastAPI 의존성이다. 헤더 → 시각 → nonce 형식 → 서명 → 재전송 순서로 확인한다.
    본문 크기 상한은 이 의존성보다 먼저 본문을 읽는 지점(BodySizeLimitMiddleware)에서 적용한다"""
    timestamp_header = request.headers.get(TIMESTAMP_HEADER, "").strip()
    nonce = request.headers.get(NONCE_HEADER, "").strip()
    signature = request.headers.get(SIGNATURE_HEADER, "").strip()
    if not timestamp_header or not nonce or not signature:
        raise _reject(request, "MISSING", ErrorCode.INTERNAL_SIGNATURE_MISSING)

    try:
        timestamp = int(timestamp_header)
    except ValueError:
        raise _reject(request, "INVALID", ErrorCode.INTERNAL_SIGNATURE_INVALID)
    if abs(_now() - timestamp) > ALLOWED_CLOCK_SKEW_S:
        raise _reject(request, "EXPIRED", ErrorCode.INTERNAL_SIGNATURE_EXPIRED)
    if not is_valid_nonce(nonce):
        raise _reject(request, "INVALID", ErrorCode.INTERNAL_SIGNATURE_INVALID)

    raw_path = request.scope.get("raw_path") or request.url.path.encode("ascii")
    raw_query = request.scope.get("query_string", b"").decode("latin-1")
    body = await request.body()
    try:
        expected = sign(
            internal_api.get_secret(),
            timestamp,
            nonce,
            request.method,
            raw_path.decode("ascii"),
            raw_query,
            body,
        )
    except (UnicodeDecodeError, ValueError):
        # 퍼센트 인코딩이 깨진 query는 서명할 수 없는 요청이므로 서명 불일치로 처리한다
        raise _reject(request, "INVALID", ErrorCode.INTERNAL_SIGNATURE_INVALID)
    if not hmac.compare_digest(expected.encode("utf-8"), signature.encode("utf-8")):
        raise _reject(request, "INVALID", ErrorCode.INTERNAL_SIGNATURE_INVALID)

    if not replay_guard.mark_first_use(nonce):
        raise _reject(request, "REPLAYED", ErrorCode.INTERNAL_SIGNATURE_REPLAYED)
