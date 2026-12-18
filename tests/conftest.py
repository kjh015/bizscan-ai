import pytest

from app.utils import signing

# 서명 테스트 전용 키다. 운영 키와 관계없다
TEST_SECRET = "bizscan-signing-test-vector-secret-0001"
ALLOWED_ORIGINS = "http://localhost:8080, https://api.bizscan.example"


@pytest.fixture(autouse=True)
def internal_api_env(monkeypatch):
    monkeypatch.setenv("INTERNAL_API_SECRET", TEST_SECRET)
    monkeypatch.setenv("ALLOWED_CALLBACK_ORIGINS", ALLOWED_ORIGINS)
    # 테스트끼리 재전송 기록을 공유하지 않도록 매번 새로 만든다
    monkeypatch.setattr(signing, "replay_guard", signing.ReplayGuard())
