"""공통 에러 응답 형식과 에러 코드를 확인한다."""

import logging

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.errors import register_exception_handlers

SECRET_DETAIL = "db-password=should-not-leak"


def _client() -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/boom")
    async def boom():
        raise RuntimeError(SECRET_DETAIL)

    @app.get("/missing")
    async def missing():
        raise HTTPException(status_code=404, detail="찾을 수 없습니다.")

    # 처리하지 못한 예외를 테스트로 다시 던지지 않고 500 응답으로 확인한다
    return TestClient(app, raise_server_exceptions=False)


def test_unexpected_exception_returns_fixed_500_without_exception_detail():
    response = _client().get("/boom")

    assert response.status_code == 500
    assert response.json() == {
        "isSuccess": False,
        "code": "COMMON500_1",
        "message": "예기치 않은 서버 에러가 발생했습니다.",
        "result": None,
    }
    assert SECRET_DETAIL not in response.text


def test_unexpected_exception_is_logged_on_server(caplog):
    with caplog.at_level(logging.ERROR, logger="app"):
        _client().get("/boom")

    # 응답에는 담지 않고 서버 로그로만 원인을 확인한다
    assert "RuntimeError" in caplog.text
    assert "/boom" in caplog.text


def test_other_http_exception_keeps_common_status_code():
    response = _client().get("/missing")

    assert response.status_code == 404
    assert response.json()["code"] == "COMMON404"
    assert response.json()["message"] == "찾을 수 없습니다."
