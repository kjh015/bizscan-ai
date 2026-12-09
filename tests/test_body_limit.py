"""서버 간 요청 본문 크기 상한과 서명 검증 적용 범위를 확인한다.

FastAPI는 본문이 있는 API에서 서명 검증 의존성보다 먼저 본문을 읽는다.
그래서 상한은 본문을 읽는 지점(미들웨어)에서 확인해야 하고, 실제 앱(app.main.app)으로 확인한다.
"""

import importlib

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.core import internal_api
from app.utils import signing

LIMIT = 1024
ANALYSIS_PATH = "/api/analysis"
# 서명 없이 호출할 수 있는 API. 여기에 없는 API는 모두 서명 검증 의존성을 사용해야 한다
PUBLIC_PATHS = {"/health"}


@pytest.fixture(scope="module")
def app():
    """실제 앱을 가져온다. 가져오는 동안만 LLM 키 확인과 Qdrant 컬렉션 확인을 대체한다.
    이 테스트는 LLM과 Qdrant를 호출하지 않는다"""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("OPENAI_API_KEY", "test-dummy-key-not-used")
        patch.setattr(QdrantClient, "collection_exists", lambda self, name: True)
        return importlib.import_module("app.main").app


@pytest.fixture
def client(app, monkeypatch):
    monkeypatch.setenv("INTERNAL_API_MAX_BODY_BYTES", str(LIMIT))
    return TestClient(app)


def _json_body(size: int) -> bytes:
    """길이가 정확히 size 바이트인 JSON 본문을 만든다"""
    base = b'{"pad":""}'
    return base[:-2] + b"a" * (size - len(base)) + base[-2:]


def test_body_over_limit_is_rejected_before_signature_check(client):
    response = client.post(
        ANALYSIS_PATH, content=_json_body(LIMIT + 1), headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 413
    assert response.json()["code"] == "INTERNAL413_1"
    assert response.json()["message"] == "서버 간 요청 본문이 허용 크기를 넘었습니다."


def test_body_over_limit_without_content_length_is_rejected(client):
    body = _json_body(LIMIT + 1)

    def chunks():
        # 길이를 알리지 않고 나눠 보내는 본문이다
        for start in range(0, len(body), 100):
            yield body[start : start + 100]

    response = client.post(ANALYSIS_PATH, content=chunks(), headers={"Content-Type": "application/json"})

    assert response.status_code == 413


def test_body_at_limit_reaches_signature_check(client):
    response = client.post(
        ANALYSIS_PATH, content=_json_body(LIMIT), headers={"Content-Type": "application/json"}
    )

    # 상한 이하는 통과시키고 서명 검증에서 거부한다
    assert response.status_code == 401


def test_rejection_log_has_reason_and_path_only(client, caplog):
    body = _json_body(LIMIT + 1)
    client.post(ANALYSIS_PATH, content=body, headers={"Content-Type": "application/json"})

    assert "reason=TOO_LARGE" in caplog.text
    assert ANALYSIS_PATH in caplog.text
    assert "aaaa" not in caplog.text


@pytest.mark.parametrize("value", ["0", "-1", "abc", "1.5"])
def test_invalid_max_body_bytes_fails_settings_validation(monkeypatch, value):
    monkeypatch.setenv("INTERNAL_API_MAX_BODY_BYTES", value)

    with pytest.raises(RuntimeError):
        internal_api.validate_settings()


def test_max_body_bytes_defaults_to_one_megabyte(monkeypatch):
    monkeypatch.delenv("INTERNAL_API_MAX_BODY_BYTES", raising=False)

    assert internal_api.get_max_body_bytes() == 1024 * 1024


def test_every_api_except_public_ones_requires_signature(app):
    unprotected = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or route.path in PUBLIC_PATHS:
            continue
        calls = {dependency.call for dependency in route.dependant.dependencies}
        if signing.verify_internal_signature not in calls:
            unprotected.append(route.path)

    assert unprotected == []
