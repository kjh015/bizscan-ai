"""Spring 서버와 주고받는 요청의 서명 키와 콜백 주소 허용 목록을 환경 변수에서 읽는다.

INTERNAL_API_SECRET은 Spring의 internal-api.secret과 같은 값이다.
ALLOWED_CALLBACK_ORIGINS는 콜백을 보내도 되는 Spring 주소(scheme://host:port)를 쉼표로 이어 적는다.
둘 중 하나라도 없으면 앱이 기동할 때 실패한다(validate_settings).
INTERNAL_API_MAX_BODY_BYTES는 요청 본문 크기 상한(바이트)이다. 없으면 1MB를 사용한다.
"""

import os
from urllib.parse import urlsplit

from dotenv import load_dotenv

load_dotenv()

MIN_SECRET_BYTES = 32
DEFAULT_MAX_BODY_BYTES = 1024 * 1024
DEFAULT_PORTS = {"http": 80, "https": 443}


def get_secret() -> bytes:
    """서명 키를 반환한다. 없거나 32바이트보다 짧으면 RuntimeError를 던진다"""
    secret = os.getenv("INTERNAL_API_SECRET", "").encode("utf-8")
    if len(secret) < MIN_SECRET_BYTES:
        raise RuntimeError(f"INTERNAL_API_SECRET은 {MIN_SECRET_BYTES}바이트 이상이어야 한다")
    return secret


def normalize_origin(scheme: str, host: str, port: int | None) -> str:
    """기본 포트를 채우고 소문자로 바꿔 'scheme://host:port' 모양으로 반환한다"""
    scheme = scheme.lower()
    if port is None:
        port = DEFAULT_PORTS.get(scheme)
    return f"{scheme}://{host.lower()}:{port}"


def get_allowed_callback_origins() -> frozenset[str]:
    """콜백을 보내도 되는 주소 목록을 반환한다. 비어 있으면 RuntimeError를 던진다"""
    origins = set()
    for raw in os.getenv("ALLOWED_CALLBACK_ORIGINS", "").split(","):
        raw = raw.strip()
        if not raw:
            continue
        parts = urlsplit(raw)
        if not parts.scheme or not parts.hostname:
            raise RuntimeError(f"ALLOWED_CALLBACK_ORIGINS의 값이 scheme://host[:port] 모양이 아니다: {raw}")
        origins.add(normalize_origin(parts.scheme, parts.hostname, parts.port))
    if not origins:
        raise RuntimeError("ALLOWED_CALLBACK_ORIGINS가 비어 있다")
    return frozenset(origins)


def get_max_body_bytes() -> int:
    """요청 본문 크기 상한을 반환한다. 양의 정수가 아니면 RuntimeError를 던진다"""
    raw = os.getenv("INTERNAL_API_MAX_BODY_BYTES", "").strip()
    if not raw:
        return DEFAULT_MAX_BODY_BYTES
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value <= 0:
        raise RuntimeError(f"INTERNAL_API_MAX_BODY_BYTES는 양의 정수여야 한다: {raw}")
    return value


def validate_settings() -> None:
    """앱이 기동할 때 호출한다. 설정이 잘못됐으면 RuntimeError를 던져 기동을 멈춘다"""
    get_secret()
    get_allowed_callback_origins()
    get_max_body_bytes()
