"""벡터 적재와 검색이 외부 응답을 기다리는 동안 이벤트 루프를 막지 않는지 확인한다.

느리게 응답하는 로컬 서버가 OpenAI와 Qdrant를 함께 대신한다.
"""

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.schemas.vector_schema import StoreSwotIngestRequest, SwotItem
from app.services.vector_service import VectorService

DELAY_S = 0.3


class SlowHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _reply(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        path = self.path.split("?")[0]
        self.server.paths.append(path)
        if path.endswith("/embeddings"):
            time.sleep(DELAY_S)
            body = {"object": "list", "model": "text-embedding-3-small", "usage": {"prompt_tokens": 7, "total_tokens": 7},
                    "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2]}]}
        elif path.endswith("/exists"):
            body = {"result": {"exists": True}, "status": "ok", "time": 0}
        elif path.endswith("/points"):
            time.sleep(DELAY_S)
            body = {"result": {"operation_id": 1, "status": "completed"}, "status": "ok", "time": 0}
        elif path.endswith("/points/query"):
            time.sleep(DELAY_S)
            point = {"id": 2, "version": 1, "score": 0.9, "payload": {"store_id": 2, "catchphrase": "문구", "full_text": "본문"}}
            body = {"result": {"points": [point]}, "status": "ok", "time": 0}
        else:
            body = {"title": "qdrant", "version": "1.16.2"}
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_PUT = do_POST = _reply

    def log_message(self, *args):
        pass


@pytest.fixture
def server(monkeypatch):
    slow = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    slow.daemon_threads = True
    slow.paths = []
    threading.Thread(target=slow.serve_forever, daemon=True).start()
    monkeypatch.setenv("QDRANT_HOST", "127.0.0.1")
    monkeypatch.setenv("QDRANT_PORT", str(slow.server_port))
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{slow.server_port}/v1")
    yield slow
    slow.shutdown()
    slow.server_close()


def longest_pause_during(action) -> tuple[float, object]:
    """action을 실행하는 동안 이벤트 루프가 다른 작업을 돌리지 못한 가장 긴 시간과 결과를 반환한다."""

    async def scenario():
        service = VectorService()
        await service.start()
        gaps, last = [], time.perf_counter()

        async def heartbeat():
            nonlocal last
            while True:
                await asyncio.sleep(0.01)
                now = time.perf_counter()
                gaps.append(now - last)
                last = now

        beat = asyncio.create_task(heartbeat())
        try:
            result = await action(service)
            await asyncio.sleep(0.02)
        finally:
            beat.cancel()
            await service.stop()
        return max(gaps), result

    return asyncio.run(scenario())


def test_ingest_does_not_block_event_loop(server):
    request = StoreSwotIngestRequest(storeId=1, catchphrase="문구", items=[
        SwotItem(type="S (강점)", keyword="키워드", description="설명", diagnosis="진단", rawText="원문"),
    ])

    pause, result = longest_pause_during(lambda s: s.ingest_store_swot(request))

    assert result["status"] == "success"
    assert any(p.endswith("/embeddings") for p in server.paths) and any(p.endswith("/points") for p in server.paths)
    assert pause < DELAY_S / 2


def test_search_does_not_block_event_loop(server):
    pause, results = longest_pause_during(lambda s: s.search_similar(1, "조용한 카페", 4))

    assert [r.store_id for r in results] == [2]
    assert pause < DELAY_S / 2
