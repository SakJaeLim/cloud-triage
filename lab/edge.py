"""점검 대상 서비스의 게이트웨이: 리버스 프록시. 백엔드 주소와 타임아웃을 요청마다 설정에서 읽는다."""

from __future__ import annotations

import json
import os
import pathlib

import httpx
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

RT = pathlib.Path(os.environ["TRIAGE_RUNTIME"])
HOP = {"connection", "keep-alive", "transfer-encoding", "host", "content-length", "content-encoding"}


async def relay(req):
    w = json.loads((RT / "wiring.json").read_text(encoding="utf-8"))
    to, wait = w["api"], w["edge"]["timeout_ms"] / 1000
    url = f"http://{to['host']}:{to['port']}{req.url.path}" + (f"?{req.url.query}" if req.url.query else "")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(wait, connect=min(wait, 2.0))) as c:
            r = await c.request(
                req.method, url, content=await req.body(), headers={k: v for k, v in req.headers.items() if k.lower() not in HOP}
            )
    except httpx.TimeoutException:
        return PlainTextResponse("504 Gateway Timeout", 504)
    except httpx.HTTPError:
        return PlainTextResponse("502 Bad Gateway", 502)
    return Response(r.content, r.status_code, headers={k: v for k, v in r.headers.items() if k.lower() not in HOP})


app = Starlette(routes=[Route("/{path:path}", relay, methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])])
