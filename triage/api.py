"""HTTP API. 진단과 조치 실행은 진행 상황을 SSE로 보낸다."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import time
from collections.abc import AsyncIterable
from contextlib import asynccontextmanager, suppress
from typing import Any
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, fix, graph, outbox, stats, store
from .actions import ACTIONS
from .causes import CAUSES
from .mask import mask
from .search import Cards, embed

log = logging.getLogger("triage.api")
flow = graph.build()


@asynccontextmanager
async def life(_: FastAPI):
    async with store.opened() as p:
        async with p.connection() as c:
            graph.cards = await Cards.load(c)
        await asyncio.to_thread(embed, ["준비"], "query")  # 첫 요청이 임베딩 모델 로딩을 기다리지 않도록 시작할 때 미리 읽는다
        if n := await store.close_cut_off():
            log.warning("이전 실행에서 중단된 사건 %d건을 닫음", n)
        t = asyncio.create_task(outbox.forever())
        yield
        t.cancel()
        with suppress(asyncio.CancelledError):
            await t


app = FastAPI(title="클라우드 장애 진단 도우미", version="1.0", lifespan=life)


def approver(authorization: str = Header(default="")) -> str:
    """승인자 확인. TRIAGE_APPROVERS=이름:토큰의sha256,… 형식으로 받는다. 토큰 원문은 서버에 두지 않는다"""
    given = hashlib.sha256(authorization.removeprefix("Bearer ").encode()).hexdigest()
    for pair in filter(None, os.environ.get("TRIAGE_APPROVERS", "").split(",")):
        name, _, want = pair.partition(":")
        if hmac.compare_digest(given, want):
            return name
    raise HTTPException(401, "승인 권한이 없습니다. 토큰을 확인해 주세요")


class Report(BaseModel):
    symptom: str = Field(min_length=2, max_length=4000)
    target: str | None = Field(default=None, max_length=40)
    key: str | None = Field(default=None, max_length=80)


class Approve(BaseModel):
    incident: UUID
    digest: str = Field(min_length=64, max_length=64)


class Ask(BaseModel):
    question: str = Field(min_length=2, max_length=500)


def sse(kind: str, data: Any) -> ServerSentEvent:
    return ServerSentEvent(event=kind, data=data)


running: set[asyncio.Task] = set()


async def keep_going(steps: AsyncIterable[ServerSentEvent]) -> AsyncIterable[ServerSentEvent]:
    """화면이 닫혀도 작업은 끝까지 실행한다. 조치 도중에 멈추면 롤백도 하지 못한다.
    작업은 별도 태스크로 실행하고, 응답은 큐에서 꺼내 보내기만 한다"""
    q: asyncio.Queue = asyncio.Queue()

    async def work():
        try:
            async for e in steps:
                q.put_nowait(e)
        finally:
            q.put_nowait(None)

    t = asyncio.create_task(work())
    running.add(t)
    t.add_done_callback(running.discard)
    while (e := await q.get()) is not None:
        yield e


@app.post("/api/incidents", response_class=EventSourceResponse)
async def diagnose(r: Report) -> AsyncIterable[ServerSentEvent]:
    async for e in keep_going(diagnosis(r)):
        yield e


async def diagnosis(r: Report) -> AsyncIterable[ServerSentEvent]:
    t0 = time.perf_counter()
    symptom = mask(r.symptom)
    iid, new = await store.open_incident(symptom, r.target, r.key)
    first = round((time.perf_counter() - t0) * 1000)
    yield sse("opened", {"incident": str(iid), "new": new, "symptom": symptom})
    if not new:
        yield sse("done", {"incident": str(iid), "why": "이미 접수한 요청입니다"})
        return
    out: dict[str, Any] = {"missing": []}
    try:
        async for c in flow.astream(
            {"incident": str(iid), "symptom": symptom, "target": r.target, "evidence": [], "missing": []},
            stream_mode=["updates", "custom"],
            version="v2",
        ):
            if c["type"] == "custom":
                d = dict(c["data"])
                yield sse(d.pop("kind"), d)
            else:
                for u in c["data"].values():
                    out["missing"] += (u or {}).get("missing", [])
                    out |= {k: v for k, v in (u or {}).items() if k != "missing"}
    except Exception as e:
        log.exception("진단이 중간에 멈춤")
        await store.finish(iid, "gave_up", first_ms=first)
        yield sse("error", {"why": f"진단이 중간에 멈췄습니다({type(e).__name__})"})
        return
    total = round((time.perf_counter() - t0) * 1000)
    f = (out.get("findings") or [None])[0]
    status = "asking" if out.get("question") else "diagnosed" if f else "gave_up"
    await store.finish(
        iid, status, target=out.get("target"), cause=f and f.cause, confidence=f.confidence if f else "모름", first_ms=first, total_ms=total
    )
    yield sse("done", {"incident": str(iid), "status": status, "missing": list(dict.fromkeys(out["missing"])), "ms": total})


@app.post("/api/approvals", status_code=201)
async def approve(a: Approve, who: str = Depends(approver)) -> dict:
    """화면이 보낸 해시가 서버가 저장된 증거로 다시 계산한 제안과 같을 때만 승인을 만든다"""
    got = await fix.current_proposal(a.incident)
    if got is None or not hmac.compare_digest(got[1].digest, a.digest):
        raise HTTPException(409, "제안 내용이 바뀌었습니다. 다시 진단해 주세요")
    r = await store.approve(a.incident, got[1].action, got[1].params, who)
    return {"approval": str(r["id"]), "expires_at": r["expires_at"].isoformat()}


@app.post("/api/approvals/{approval}/run", response_class=EventSourceResponse)
async def execute(approval: UUID, who: str = Depends(approver)) -> AsyncIterable[ServerSentEvent]:
    async for e in keep_going(repair(approval)):
        yield e


async def repair(approval: UUID) -> AsyncIterable[ServerSentEvent]:
    try:
        async for d in fix.run(approval):
            yield sse(d.pop("kind"), d)
    except store.NoApproval as e:
        yield sse("refused", {"why": str(e)})


@app.get("/api/incidents")
async def recent() -> list[dict]:
    async with store.pool.connection() as c:
        rows = await (
            await store.rows(c).execute(
                """select id, opened_at, target, cause, confidence, status, total_ms, left(symptom, 120) as symptom
                   from ops.incident order by opened_at desc limit 30"""
            )
        ).fetchall()
    return [{**r, "title": CAUSES[r["cause"]].title if r["cause"] else None} for r in rows]


@app.get("/api/incidents/{iid}")
async def one(iid: UUID) -> dict:
    async with store.pool.connection() as c:
        i = await (await store.rows(c).execute("select * from ops.incident where id = %s", (iid,))).fetchone()
        if not i:
            raise HTTPException(404, "존재하지 않는 사건입니다")
        ev = await (
            await store.rows(c).execute(
                "select id, round, probe, target, ok, result, took_ms, at from ops.evidence where incident_id = %s order by id", (iid,)
            )
        ).fetchall()
        ac = await (
            await store.rows(c).execute(
                """select a.action, a.approver, a.approved_at, r.outcome, r.rolled_back, r.finished_at
                   from ops.approval a left join ops.action_run r on r.approval_id = a.id
                   where a.incident_id = %s order by a.approved_at""",
                (iid,),
            )
        ).fetchall()
    return {"incident": i, "evidence": ev, "actions": [{**x, "title": ACTIONS[x["action"]].title} for x in ac]}


@app.post("/api/stats")
async def ask_stats(a: Ask) -> dict:
    return stats.label(await stats.answer(a.question))


@app.get("/api/audit")
async def audit() -> dict:
    broken = await store.verify_audit()
    async with store.pool.connection() as c:
        n = (await (await c.execute("select count(*) from ops.audit")).fetchone())[0]
    return {"lines": n, "ok": broken is None, "broken": broken}


@app.get("/api/catalog")
async def catalog() -> dict:
    s = config.catalog()["services"]
    return {
        "entry": config.catalog()["entry"],
        "services": [{"id": k, "title": v["title"], "kind": v["kind"], "depends_on": v.get("depends_on", [])} for k, v in s.items()],
    }


@app.get("/healthz", include_in_schema=False)
async def alive() -> dict:
    return {"ok": True}


@app.get("/readyz", include_in_schema=False)
async def ready(res: Response) -> dict:
    """데이터베이스에 접속하지 못하면 준비되지 않은 것이다. 모델은 없어도 응답할 수 있으므로 상태만 알린다"""
    from .llm import breaker

    try:
        async with store.pool.connection(timeout=1) as c:
            await c.execute("select 1")
        db = True
    except Exception:
        db, res.status_code = False, 503
    return {"db": db, "model": breaker.state, "cards": len(graph.cards.by) if graph.cards else 0}


if (config.ROOT / "web/dist").is_dir():
    app.mount("/", StaticFiles(directory=config.ROOT / "web/dist", html=True), name="web")
