"""점검 대상 서비스: 주문 API. 새로 접속할 때마다 데이터베이스 주소와 비밀번호를 다시 읽는다(psycopg_pool 3.3부터 함수를 받는다)."""

from __future__ import annotations

import json
import os
import pathlib
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from psycopg import OperationalError
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool, PoolTimeout

RT = pathlib.Path(os.environ["TRIAGE_RUNTIME"])


def wiring() -> dict:
    return json.loads((RT / "wiring.json").read_text(encoding="utf-8"))


def conninfo() -> str:
    w = wiring()["db"]
    secret = (RT / "secrets/db.txt").read_text().strip()
    return make_conninfo(
        host=w["host"],
        port=w["port"],
        dbname=w["database"],
        user=w["user"],
        password=secret,
        connect_timeout=2,
        application_name="shop",
    )


@asynccontextmanager
async def life(app: FastAPI):
    async with AsyncConnectionPool(
        conninfo,
        min_size=0,
        max_size=6,
        timeout=3,
        max_idle=20,
        reconnect_timeout=2,
        open=False,
        check=AsyncConnectionPool.check_connection,
    ) as p:
        app.state.pool = p
        yield


app = FastAPI(lifespan=life)


@app.middleware("http")
async def cors(req: Request, go):
    """허용 목록에 있는 출처에만 CORS 헤더를 붙인다"""
    o = req.headers.get("origin")
    res = Response(status_code=204) if req.method == "OPTIONS" else await go(req)
    if o and o in wiring()["api"].get("origins", []):
        res.headers["Access-Control-Allow-Origin"] = o
        res.headers["Vary"] = "Origin"
        res.headers["Access-Control-Allow-Methods"] = "GET, POST"
    return res


async def query(sql: str, args=(), wait: str = "5s"):
    try:
        async with app.state.pool.connection() as c:
            await c.execute(f"set local statement_timeout = '{wait}'")
            return await (await c.execute(sql, args)).fetchall()
    except (OperationalError, PoolTimeout) as e:
        raise HTTPException(503, "데이터베이스에 연결하지 못했습니다") from e


@app.get("/healthz")
async def health():
    return {"ok": True}


@app.get("/orders")
async def orders(customer: int = 77):
    r = await query(
        "select id, item, amount, status from public.orders where customer_id = %s order by created_at desc limit 10", (customer,)
    )
    return [{"id": a, "item": b, "amount": c, "status": d} for a, b, c, d in r]


@app.post("/orders/{oid}/ship")
async def ship(oid: int):
    r = await query("update public.orders set status = 'shipped' where id = %s returning id", (oid,), "20s")
    if not r:
        raise HTTPException(404, "존재하지 않는 주문입니다")
    return {"id": r[0][0]}


@app.get("/report")
async def report():
    """월 매출. 무거운 집계 쿼리를 1.2초로 고정해 재현한다"""
    r = await query("select count(*), pg_sleep(1.2)::text from public.orders where id < 100")
    return {"orders": r[0][0]}
