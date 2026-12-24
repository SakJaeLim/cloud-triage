"""언어 모델 호출. 모델이 멈춰도 진단은 끝나야 하므로 앞단에 서킷 브레이커를 둔다.

모델은 원인을 정하지 않는다. 하는 일은 네 가지다: 증상 글에서 대상 고르기, 추가 점검 고르기, 설명 문장 쓰기, 통계 질문을 SQL로 바꾸기.
"""

from __future__ import annotations

import time
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from . import config
from .mask import mask

T = TypeVar("T", bound=BaseModel)


class ModelDown(Exception):
    """모델을 호출할 수 없음. 호출한 쪽은 규칙 결과로 응답한다"""


class Breaker:
    """연속 세 번 실패하면 열리고, 30초 뒤 한 번만 시험 호출한다"""

    def __init__(self, fails: int = 3, cool_s: float = 30.0, clock=time.monotonic):
        self.fails, self.cool_s, self.clock = fails, cool_s, clock
        self.n, self.opened, self.probing = 0, None, False

    @property
    def state(self) -> str:
        if self.opened is None:
            return "closed"
        return "half_open" if self.clock() - self.opened >= self.cool_s else "open"

    def allow(self) -> bool:
        if self.state == "closed":
            return True
        if self.state == "half_open" and not self.probing:
            self.probing = True
            return True
        return False

    def done(self, ok: bool) -> None:
        self.probing = False
        if ok:
            self.n, self.opened = 0, None
            return
        self.n += 1
        if self.n >= self.fails or self.opened is not None:
            self.opened = self.clock()


breaker = Breaker()

MAX_BUSY = 2  # 한 건에 4초쯤 걸린다. 더 기다리게 하면 12초 뒤 타임아웃만 나고 답은 받지 못한다
busy = 0


def why(e: Exception, timeout: float) -> str:
    """화면에 표시할 이유"""
    if isinstance(e, httpx.ConnectError | httpx.ConnectTimeout):
        return "서버에 연결할 수 없음"
    if isinstance(e, httpx.TimeoutException):
        return f"{timeout:.0f}초 안에 끝나지 않음"
    return f"HTTP {e.response.status_code}" if isinstance(e, httpx.HTTPStatusError) else type(e).__name__


async def ask(shape: type[T], system: str, user: str, *, timeout: float = 12.0, max_tokens: int = 400) -> T:
    """정해진 JSON 스키마로만 응답을 받는다. 스키마가 틀리면 한 번 더 요청하고, 그래도 틀리면 응답이 없는 것으로 처리한다"""
    global busy
    if busy >= MAX_BUSY:  # 대기열이 밀려서 생긴 타임아웃은 모델의 고장이 아니다. 서킷 브레이커에 넘기지 않고 여기서 거른다
        raise ModelDown("요청이 몰려 호출하지 않음")
    if not breaker.allow():
        raise ModelDown("서킷 브레이커 열림")
    body = {
        "model": config.MODEL,
        "stream": False,
        "think": False,  # 끄지 않으면 이 모델에서는 Ollama가 format을 무시한다(0.40.25에서 확인)
        "keep_alive": "10m",
        "format": shape.model_json_schema(),
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": max_tokens},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": mask(user)}],
    }
    busy += 1
    try:
        async with httpx.AsyncClient(base_url=config.OLLAMA, timeout=httpx.Timeout(timeout, connect=1.0)) as c:
            for last in (False, True):
                res = await c.post("/api/chat", json=body)
                res.raise_for_status()
                try:
                    out = shape.model_validate_json(res.json()["message"]["content"])
                    breaker.done(True)
                    return out
                except ValidationError as e:
                    if last:
                        raise ModelDown("스키마에 맞지 않는 응답") from e
                    body["messages"].append({"role": "user", "content": "JSON 형식이 틀렸습니다. 스키마에 맞춰 다시 답하세요."})
    except (httpx.HTTPError, KeyError) as e:
        breaker.done(False)
        raise ModelDown(why(e, timeout)) from e
    except ModelDown:
        breaker.done(True)  # 서버는 정상이고 형식만 틀렸으므로 서킷 브레이커를 열지 않는다
        raise
    finally:
        busy -= 1
    raise ModelDown("응답 없음")
