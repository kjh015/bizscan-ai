"""서명 규격과 서명 검증 의존성을 확인한다.

테스트 벡터는 Spring의 InternalApiSignerTest와 같은 값이다. 두 서버가 같은 입력에 같은 서명을 만드는지 함께 확인한다.
기대값은 구현과 별개로 계산해 적었다.
"""

import asyncio
import json

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from tenacity import wait_none

from app.core.errors import register_exception_handlers
from app.utils import signing
from app.utils.client_manager import HttpClientManager
from tests.conftest import TEST_SECRET

SECRET = TEST_SECRET.encode()
TIMESTAMP = 1765180800
NONCE = "c9f0f895fb98ab9159f51fd0297e236d"
OTHER_NONCE = "00000000000000000000000000000000"

CALLBACK_PATH = "/api/analysis/callback/swots"
CALLBACK_BODY = b'{"request_id":"550e8400-e29b-41d4-a716-446655440000","status":"SWOT_PROCESSING"}'
CALLBACK_SIGNATURE = "v1=2e0e2ef2130581816346d9c93d47e43ce0113e7263b7b3db75be147cd5a1efba"

SUMMARY_PATH = "/api/swot/summary"
SUMMARY_QUERY = (
    "keyword=%EC%84%B1%EC%88%98%EB%8F%99+%EC%B9%B4%ED%8E%98&category=%EC%B9%B4%ED%8E%98"
    "&address=%EC%84%9C%EC%9A%B8%20%EC%84%B1%EB%8F%99%EA%B5%AC&storeName="
)
SUMMARY_CANONICAL_QUERY = (
    "address=%EC%84%9C%EC%9A%B8%20%EC%84%B1%EB%8F%99%EA%B5%AC&category=%EC%B9%B4%ED%8E%98"
    "&keyword=%EC%84%B1%EC%88%98%EB%8F%99%20%EC%B9%B4%ED%8E%98&storeName="
)
SUMMARY_SIGNATURE = "v1=f1d4638945147d2b2ff32ac45915d820c2c6bcca25870ccbbef8e3d2ad082b4d"

ANALYSIS_PATH = "/api/analysis"
ANALYSIS_BODY = b'{"requestId":"550e8400-e29b-41d4-a716-446655440000"}'
OTHER_SECRET = b"bizscan-signing-test-vector-secret-9999"


# 테스트 벡터


def test_sign_matches_callback_test_vector():
    assert signing.sign(SECRET, TIMESTAMP, NONCE, "POST", CALLBACK_PATH, None, CALLBACK_BODY) == CALLBACK_SIGNATURE


def test_sign_matches_summary_test_vector():
    assert signing.sign(SECRET, TIMESTAMP, NONCE, "GET", SUMMARY_PATH, SUMMARY_QUERY, b"") == SUMMARY_SIGNATURE


def test_canonical_query_sorts_and_reencodes():
    assert signing.canonical_query(SUMMARY_QUERY) == SUMMARY_CANONICAL_QUERY


def test_sign_is_same_for_plus_and_percent_encoded_space():
    plus = signing.sign(SECRET, TIMESTAMP, NONCE, "GET", SUMMARY_PATH, "q=a+b", b"")
    percent = signing.sign(SECRET, TIMESTAMP, NONCE, "GET", SUMMARY_PATH, "q=a%20b", b"")
    assert plus == percent


def test_sign_request_signs_what_httpx_sends(monkeypatch):
    monkeypatch.setattr(signing, "_now", lambda: TIMESTAMP)
    monkeypatch.setattr(signing, "new_nonce", lambda: NONCE)
    request = httpx.Request(
        "GET",
        "http://spring:8080" + SUMMARY_PATH,
        params={"keyword": "성수동 카페", "category": "카페", "address": "서울 성동구", "storeName": ""},
    )

    signing.sign_request(request)

    assert request.headers[signing.TIMESTAMP_HEADER] == str(TIMESTAMP)
    assert request.headers[signing.NONCE_HEADER] == NONCE
    assert request.headers[signing.SIGNATURE_HEADER] == SUMMARY_SIGNATURE


def test_sign_differs_when_only_nonce_differs():
    assert signing.sign(SECRET, TIMESTAMP, OTHER_NONCE, "POST", CALLBACK_PATH, None, CALLBACK_BODY) != CALLBACK_SIGNATURE


def test_new_nonce_is_valid_and_unique():
    first, second = signing.new_nonce(), signing.new_nonce()

    assert signing.is_valid_nonce(first) and signing.is_valid_nonce(second)
    assert first != second


@pytest.mark.parametrize(
    "nonce",
    [
        None,
        "",
        "c9f0f895fb98ab9159f51fd0297e236",
        "c9f0f895fb98ab9159f51fd0297e236d0",
        "C9F0F895FB98AB9159F51FD0297E236D",
        "c9f0f895fb98ab9159f51fd0297e236g",
    ],
)
def test_is_valid_nonce_rejects_malformed_values(nonce):
    assert not signing.is_valid_nonce(nonce)


# 서명 검증 의존성: 정상 / 헤더 없음 / 만료 / 변조 / 경로 재사용 / 재전송 / 키 불일치


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(signing, "_now", lambda: TIMESTAMP)
    app = FastAPI()
    register_exception_handlers(app)

    @app.post(ANALYSIS_PATH, dependencies=[Depends(signing.verify_internal_signature)])
    async def analysis(payload: dict):
        return {"ok": True}

    @app.post("/api/vector/ingest", dependencies=[Depends(signing.verify_internal_signature)])
    async def ingest(payload: dict):
        return {"ok": True}

    return TestClient(app)


def _headers(signature: str, timestamp: int = TIMESTAMP, nonce: str | None = NONCE) -> dict:
    headers = {
        "Content-Type": "application/json",
        signing.TIMESTAMP_HEADER: str(timestamp),
        signing.SIGNATURE_HEADER: signature,
    }
    if nonce is not None:
        headers[signing.NONCE_HEADER] = nonce
    return headers


def _signature(
    path: str = ANALYSIS_PATH,
    body: bytes = ANALYSIS_BODY,
    secret: bytes = SECRET,
    timestamp: int = TIMESTAMP,
    nonce: str = NONCE,
):
    return signing.sign(secret, timestamp, nonce, "POST", path, "", body)


def test_signed_request_passes(client):
    response = client.post(ANALYSIS_PATH, content=ANALYSIS_BODY, headers=_headers(_signature()))

    assert response.status_code == 200


def test_request_without_headers_is_rejected(client):
    response = client.post(ANALYSIS_PATH, content=ANALYSIS_BODY, headers={"Content-Type": "application/json"})

    assert response.status_code == 401
    assert response.json()["code"] == "INTERNAL401_1"


def test_request_without_nonce_is_rejected(client):
    response = client.post(ANALYSIS_PATH, content=ANALYSIS_BODY, headers=_headers(_signature(), nonce=None))

    assert response.status_code == 401
    assert response.json()["code"] == "INTERNAL401_1"


def test_request_with_malformed_nonce_is_rejected(client):
    response = client.post(ANALYSIS_PATH, content=ANALYSIS_BODY, headers=_headers(_signature(), nonce="not-a-nonce"))

    assert response.status_code == 401
    assert response.json()["code"] == "INTERNAL401_3"


def test_request_with_swapped_nonce_is_rejected(client):
    response = client.post(ANALYSIS_PATH, content=ANALYSIS_BODY, headers=_headers(_signature(), nonce=OTHER_NONCE))

    assert response.status_code == 401
    assert response.json()["code"] == "INTERNAL401_3"


def test_same_body_in_same_second_with_different_nonces_is_accepted(client):
    first = client.post(ANALYSIS_PATH, content=ANALYSIS_BODY, headers=_headers(_signature()))
    second = client.post(
        ANALYSIS_PATH, content=ANALYSIS_BODY, headers=_headers(_signature(nonce=OTHER_NONCE), nonce=OTHER_NONCE)
    )

    assert first.status_code == 200
    assert second.status_code == 200


def test_request_signed_too_long_ago_is_rejected(client):
    old = TIMESTAMP - 301

    response = client.post(ANALYSIS_PATH, content=ANALYSIS_BODY, headers=_headers(_signature(timestamp=old), old))

    assert response.status_code == 401
    assert response.json()["code"] == "INTERNAL401_2"


def test_tampered_body_is_rejected(client):
    tampered = ANALYSIS_BODY.replace(b'440000"', b'440001"')

    response = client.post(ANALYSIS_PATH, content=tampered, headers=_headers(_signature()))

    assert len(tampered) == len(ANALYSIS_BODY) and tampered != ANALYSIS_BODY
    assert response.status_code == 401
    assert response.json()["code"] == "INTERNAL401_3"


def test_signature_for_another_path_is_rejected(client):
    response = client.post("/api/vector/ingest", content=ANALYSIS_BODY, headers=_headers(_signature()))

    assert response.status_code == 401
    assert response.json()["code"] == "INTERNAL401_3"


def test_replayed_request_is_rejected(client):
    headers = _headers(_signature())

    first = client.post(ANALYSIS_PATH, content=ANALYSIS_BODY, headers=headers)
    second = client.post(ANALYSIS_PATH, content=ANALYSIS_BODY, headers=headers)

    assert first.status_code == 200
    assert second.status_code == 401
    assert second.json()["code"] == "INTERNAL401_4"


def test_request_signed_with_another_secret_is_rejected(client):
    response = client.post(ANALYSIS_PATH, content=ANALYSIS_BODY, headers=_headers(_signature(secret=OTHER_SECRET)))

    assert response.status_code == 401
    assert response.json()["code"] == "INTERNAL401_3"


def test_rejection_log_has_reason_but_no_signature(client, caplog):
    signature = _signature(secret=OTHER_SECRET)

    with caplog.at_level("WARNING", logger="app"):
        client.post(ANALYSIS_PATH, content=ANALYSIS_BODY, headers=_headers(signature))

    assert "reason=INVALID" in caplog.text
    assert f"path={ANALYSIS_PATH}" in caplog.text
    assert signature[3:] not in caplog.text
    assert NONCE not in caplog.text


# 재전송 기록


def test_replay_guard_rejects_same_nonce_until_ttl_passes():
    guard = signing.ReplayGuard(ttl_s=600)

    first = guard.mark_first_use(NONCE, now=1000.0)
    within_ttl = guard.mark_first_use(NONCE, now=1599.0)
    after_ttl = guard.mark_first_use(NONCE, now=1600.0)

    assert (first, within_ttl, after_ttl) == (True, False, True)


def test_replay_guard_drops_only_expired_records():
    guard = signing.ReplayGuard(ttl_s=600)
    guard.mark_first_use("a" * 32, now=1000.0)
    guard.mark_first_use("b" * 32, now=1100.0)
    guard.mark_first_use("c" * 32, now=1200.0)

    guard.mark_first_use("d" * 32, now=1700.0)

    assert list(guard._seen) == ["c" * 32, "d" * 32]


def test_replay_guard_keeps_rejecting_records_that_are_not_expired_after_cleanup():
    guard = signing.ReplayGuard(ttl_s=600)
    guard.mark_first_use("a" * 32, now=1000.0)
    guard.mark_first_use("b" * 32, now=1100.0)

    guard.mark_first_use("c" * 32, now=1650.0)

    assert guard.mark_first_use("b" * 32, now=1651.0) is False
    assert guard.mark_first_use("a" * 32, now=1651.0) is True


# 콜백 재시도


def test_send_callback_signs_each_attempt_with_new_timestamp_and_nonce(monkeypatch):
    from app.utils import http_utils

    timestamps = iter([TIMESTAMP, TIMESTAMP + 2])
    monkeypatch.setattr(signing, "_now", lambda: next(timestamps))
    nonces = iter([NONCE, OTHER_NONCE])
    monkeypatch.setattr(signing, "new_nonce", lambda: next(nonces))
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(503 if len(sent) == 1 else 200)

    async def run():
        HttpClientManager.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            await http_utils.send_callback.retry_with(wait=wait_none())(
                "http://localhost:8080" + CALLBACK_PATH, json.loads(CALLBACK_BODY)
            )
        finally:
            await HttpClientManager.client.aclose()
            HttpClientManager.client = None

    asyncio.run(run())

    assert [r.headers[signing.TIMESTAMP_HEADER] for r in sent] == [str(TIMESTAMP), str(TIMESTAMP + 2)]
    assert [r.headers[signing.NONCE_HEADER] for r in sent] == [NONCE, OTHER_NONCE]
    assert sent[0].headers[signing.SIGNATURE_HEADER] == CALLBACK_SIGNATURE
    assert sent[1].headers[signing.SIGNATURE_HEADER] == signing.sign(
        SECRET, TIMESTAMP + 2, OTHER_NONCE, "POST", CALLBACK_PATH, "", CALLBACK_BODY
    )
    assert sent[0].content == CALLBACK_BODY
