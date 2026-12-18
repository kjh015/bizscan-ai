"""콜백 주소 허용 목록과 기동 시 설정 확인을 테스트한다."""

import json
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core import internal_api
from app.core.errors import register_exception_handlers
from app.schemas.analysis_schema import AnalysisStoreRequest
from app.utils import signing

ALLOWED_BASE = "http://localhost:8080"
CALLBACK_FIELDS = ("swotCallbackUrl", "actionPlanCallbackUrl", "actionDetailCallbackUrl", "failCallbackUrl")


def _payload(**overrides) -> dict:
    payload = {
        "storeId": 1,
        "name": "문화제빵",
        "address": "서울 종로구 돈화문로 65 1층",
        "category": "카페/베이커리",
        "categoryDetail": "베이커리/디저트",
        "price": "1만원 미만",
        "target": "동네 주민",
        "painPoint": "신규 손님이 너무 안 와요(모객)",
        "signature": "마늘빵",
        "tags": [{"type": "분위기", "name": "#뷰맛집"}],
        "requestId": "550e8400-e29b-41d4-a716-446655440000",
        "swotCallbackUrl": ALLOWED_BASE + "/api/analysis/callback/swots",
        "actionPlanCallbackUrl": ALLOWED_BASE + "/api/analysis/callback/action-plans",
        "actionDetailCallbackUrl": ALLOWED_BASE + "/api/analysis/callback/action-details",
        "failCallbackUrl": ALLOWED_BASE + "/api/analysis/callback/fail",
    }
    payload.update(overrides)
    return payload


def test_callback_urls_on_allowed_origin_pass():
    request = AnalysisStoreRequest.model_validate(_payload())

    assert str(request.fail_callback_url) == ALLOWED_BASE + "/api/analysis/callback/fail"


def test_default_port_matches_origin_without_port():
    request = AnalysisStoreRequest.model_validate(
        _payload(failCallbackUrl="https://API.bizscan.example/api/analysis/callback/fail")
    )

    assert request.fail_callback_url.host == "api.bizscan.example"


@pytest.mark.parametrize("field", CALLBACK_FIELDS)
@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data",
        "http://localhost:8081/api/analysis/callback/swots",
        "https://localhost:8080/api/analysis/callback/swots",
        "http://localhost.attacker.example:8080/api/analysis/callback/swots",
    ],
)
def test_callback_url_on_other_origin_is_rejected(field, url):
    with pytest.raises(ValidationError, match="허용한 콜백 주소가 아니다"):
        AnalysisStoreRequest.model_validate(_payload(**{field: url}))


def test_unsigned_request_is_rejected_before_body_validation():
    app = FastAPI()
    register_exception_handlers(app)

    @app.post("/api/analysis", dependencies=[Depends(signing.verify_internal_signature)])
    async def analysis(request: AnalysisStoreRequest):
        return {"ok": True}

    response = TestClient(app).post(
        "/api/analysis", json=_payload(failCallbackUrl="http://169.254.169.254/latest/meta-data")
    )

    assert response.status_code == 401
    assert response.json()["code"] == "INTERNAL401_1"


def _signed_post(monkeypatch, payload: dict):
    monkeypatch.setattr(signing, "_now", lambda: 1765180800)
    app = FastAPI()
    register_exception_handlers(app)

    @app.post("/api/analysis", dependencies=[Depends(signing.verify_internal_signature)])
    async def analysis(request: AnalysisStoreRequest):
        return {"ok": True}

    raw = json.dumps(payload).encode()
    nonce = signing.new_nonce()
    signature = signing.sign(internal_api.get_secret(), 1765180800, nonce, "POST", "/api/analysis", "", raw)
    response = TestClient(app).post(
        "/api/analysis",
        content=raw,
        headers={
            "Content-Type": "application/json",
            signing.TIMESTAMP_HEADER: "1765180800",
            signing.NONCE_HEADER: nonce,
            signing.SIGNATURE_HEADER: signature,
        },
    )

    return response


def test_signed_request_with_other_origin_gets_422(monkeypatch):
    response = _signed_post(monkeypatch, _payload(failCallbackUrl="http://169.254.169.254/latest/meta-data"))

    assert response.status_code == 422
    assert response.json()["code"] == "INTERNAL422_1"
    assert response.json()["isSuccess"] is False
    # 요청에 담긴 주소를 응답에 그대로 반환하지 않는다
    assert "169.254.169.254" not in response.text


def test_signed_request_with_invalid_body_gets_common_422(monkeypatch):
    payload = _payload()
    del payload["name"]
    response = _signed_post(monkeypatch, payload)

    assert response.status_code == 422
    assert response.json()["code"] == "COMMON422_1"
    # 어떤 필드가 잘못됐는지만 반환하고 입력값은 반환하지 않는다
    assert response.json()["result"] == ["body.name"]
    assert "문화제빵" not in response.text


@pytest.mark.parametrize(
    "secret, origins",
    [
        ("", ALLOWED_BASE),
        ("0123456789abcdef0123456789abcde", ALLOWED_BASE),
        ("0123456789abcdef0123456789abcdef", ""),
        ("0123456789abcdef0123456789abcdef", "localhost:8080"),
    ],
)
def test_validate_settings_fails_when_secret_or_origins_are_invalid(monkeypatch, secret, origins):
    monkeypatch.setenv("INTERNAL_API_SECRET", secret)
    monkeypatch.setenv("ALLOWED_CALLBACK_ORIGINS", origins)

    with pytest.raises(RuntimeError):
        internal_api.validate_settings()


def test_validate_settings_passes_with_32_byte_secret_and_origins(monkeypatch):
    monkeypatch.setenv("INTERNAL_API_SECRET", "0123456789abcdef0123456789abcdef")
    monkeypatch.setenv("ALLOWED_CALLBACK_ORIGINS", ALLOWED_BASE)

    internal_api.validate_settings()
