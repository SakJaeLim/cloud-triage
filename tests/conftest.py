"""실습 환경이 필요한 테스트의 픽스처. 먼저 python -m lab.ctl up을 실행한다."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lab import ctl  # noqa: E402

RT = ctl.RT
os.environ["TRIAGE_RUNTIME"] = str(RT)
if (RT / "env.json").exists():
    os.environ.update(json.loads((RT / "env.json").read_text()))
os.environ.setdefault("OLLAMA_URL", "http://127.0.0.1:9")  # 테스트에서는 모델이 없는 상태가 기본이다


def pytest_collection_modifyitems(items):
    ports = [p for _, p, _ in ctl.DBS.values()] + [ctl.WEB[n][1] for n in ("edge", "api")]
    up = (RT / "env.json").exists() and all(ctl.listening(p) for p in ports)
    for i in items:
        if "lab" in i.keywords and not up:
            i.add_marker(pytest.mark.skip(reason="실습 환경이 꺼져 있음: python -m lab.ctl up"))


@pytest.fixture(scope="session")
async def ready():
    """이 프로세스에서 저장소 풀을 열고 카드를 읽는다"""
    from triage import graph, store
    from triage.search import Cards

    async with store.opened() as p:
        async with p.connection() as c:
            graph.cards = await Cards.load(c)
        yield


@pytest.fixture
def lab():
    """테스트 앞뒤로 장애를 해제한다"""
    from lab import faults

    faults.clear()
    yield faults
    faults.clear()


@pytest.fixture(scope="session")
def server():
    """별도 프로세스로 실행한 서버. 첫 이벤트 도착 시간은 실제 연결로 측정해야 한다. 모델 주소는 닫힌 포트다"""
    env = {**os.environ, "OLLAMA_URL": "http://127.0.0.1:9", "TRIAGE_APPROVERS": APPROVERS, "PYTHONPATH": str(ROOT)}
    p = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "triage.api:app", "--port", str(18091 + ctl.SHIFT), "--log-level", "warning"], cwd=ROOT, env=env
    )
    url = f"http://127.0.0.1:{18091 + ctl.SHIFT}"
    for _ in range(150):
        try:
            if httpx.get(url + "/readyz", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    yield url
    p.terminate()
    p.wait(10)


TOKEN = "night-duty-token-for-tests"
APPROVERS = "당직자:" + __import__("hashlib").sha256(TOKEN.encode()).hexdigest()


def events(url: str, body: dict | None = None, **k) -> list[tuple[str, dict, float]]:
    """SSE를 읽어 (종류, 내용, 도착 시각) 목록으로 반환한다"""
    out, kind, t0 = [], "", time.perf_counter()
    with httpx.stream("POST", url, json=body, timeout=60, **k) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if line.startswith("event:"):
                kind = line[6:].strip()
            elif line.startswith("data:"):
                out.append((kind, json.loads(line[5:]), time.perf_counter() - t0))
    return out


@pytest.fixture
def fake_model(monkeypatch):
    """요청을 기록하고 정해 둔 응답을 반환하는 가짜 모델 서버"""
    seen: list[dict] = []
    answers: list[dict] = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
            a = answers.pop(0) if answers else {"summary": "게이트웨이가 먼저 연결을 끊었습니다.", "evidence": []}
            a = a(seen[-1]) if callable(a) else a
            b = json.dumps({"message": {"content": json.dumps(a, ensure_ascii=False)}}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *_):
            pass

    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    from triage import config, llm

    monkeypatch.setattr(config, "OLLAMA", f"http://127.0.0.1:{s.server_port}")
    monkeypatch.setattr(llm, "breaker", llm.Breaker())
    yield seen, answers
    s.shutdown()
