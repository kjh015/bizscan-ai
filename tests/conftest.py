import os

import pytest

# 앱 모듈은 불러올 때 키가 있는지 확인한다. 테스트는 OpenAI를 호출하지 않으므로 실제 키 대신 이 값을 쓴다
os.environ["OPENAI_API_KEY"] = "test-dummy-key-not-used"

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
