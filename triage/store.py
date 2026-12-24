"""사건, 증거, 승인, 감사 로그를 저장한다. 모든 글은 마스킹한 뒤에 저장한다."""

from __future__ import annotations

import hashlib
import json
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from . import config
from .mask import mask, mask_all
from .models import Evidence

pool: AsyncConnectionPool | None = None


@asynccontextmanager
async def opened():
    """앱이 켜질 때 풀을 열고 꺼질 때 닫는다. 최대 8개는 저장소의 연결 한도와 인스턴스 수에 맞춘 값이다(docs/05_operate.md)"""
    global pool
    async with AsyncConnectionPool(config.dsn("app"), min_size=1, max_size=8, timeout=5, open=False) as p:
        pool = p
        yield p
    pool = None


def rows(c: psycopg.AsyncConnection) -> psycopg.AsyncCursor:
    """행을 dict로 받는 커서. row_factory를 연결에 지정하면 풀에 반납한 뒤에도 남아 다른 코드에 영향을 준다"""
    return c.cursor(row_factory=dict_row)


def digest(incident: UUID | str, action: str, params: dict[str, Any]) -> str:
    """승인한 내용의 해시. 승인과 실행 사이에 값이 바뀌면 달라진다"""
    return hashlib.sha256(
        json.dumps([str(incident), action, params], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


async def audit(c: psycopg.AsyncConnection, actor: str, kind: str, body: dict[str, Any]) -> tuple[int, str]:
    """한 줄을 기록하고 그 줄의 번호와 해시를 반환한다"""
    r = await c.execute(
        "insert into ops.audit(actor, kind, body) values (%s, %s, %s) returning seq, hash", (actor, kind, Jsonb(mask_all(body)))
    )
    return await r.fetchone()


async def open_incident(symptom: str, target: str | None, key: str | None) -> tuple[UUID, bool]:
    """같은 멱등 키로 두 번 요청하면 처음 만든 사건을 반환한다. 두 번째 값은 새로 만들었는지 여부다"""
    symptom = mask(symptom)  # 호출하는 쪽이 이미 마스킹했어도 저장 직전에 한 번 더 한다
    async with pool.connection() as c:
        r = await (
            await c.execute(
                "insert into ops.incident(symptom, target, idem_key) values (%s, %s, %s) on conflict (idem_key) do nothing returning id",
                (symptom, target, key),
            )
        ).fetchone()
        if r is None:
            r = await (await c.execute("select id from ops.incident where idem_key = %s", (key,))).fetchone()
            return r[0], False
        await audit(c, "user", "incident.opened", {"incident": str(r[0]), "symptom": symptom, "target": target})
        return r[0], True


async def add_evidence(incident: UUID, ev: list[Evidence]) -> list[Evidence]:
    async with pool.connection() as c:
        for e in ev:
            r = await (
                await c.execute(
                    """insert into ops.evidence(incident_id, round, probe, target, ok, result, took_ms)
                       values (%s, %s, %s, %s, %s, %s, %s) returning id""",
                    (incident, e.round, e.probe, e.target, e.ok, Jsonb(mask_all(e.result)), e.took_ms),
                )
            ).fetchone()
            e.id = r[0]
        await audit(
            c,
            "assistant",
            "probe.ran",
            {"incident": str(incident), "probes": [{"id": e.id, "probe": e.probe, "target": e.target, "ok": e.ok} for e in ev]},
        )
    return ev


async def finish(
    incident: UUID,
    status: str,
    *,
    target: str | None = None,
    cause: str | None = None,
    confidence: str | None = None,
    first_ms: int | None = None,
    total_ms: int | None = None,
) -> None:
    """상태를 바꾸고, 같은 트랜잭션에서 알림을 아웃박스에 넣는다. 저장만 되고 알림이 누락되는 일이 없다.

    알림에는 감사 로그의 마지막 번호와 해시를 함께 넣는다. 해시 체인만으로는 마지막 몇 줄을 통째로 지운 것을 알 수 없지만,
    외부로 나간 번호가 저장소에 없으면 드러난다."""
    async with pool.connection() as c:
        await c.execute(
            """update ops.incident set status = %s,
                 target = coalesce(%s, target), cause = coalesce(%s, cause), confidence = coalesce(%s, confidence),
                 first_event_ms = coalesce(%s, first_event_ms), total_ms = coalesce(%s, total_ms),
                 closed_at = case when %s in ('resolved', 'rolled_back', 'gave_up') then now() else closed_at end
               where id = %s""",
            (status, target, cause, confidence, first_ms, total_ms, status, incident),
        )
        seq, head = await audit(c, "assistant", f"incident.{status}", {"incident": str(incident), "cause": cause, "confidence": confidence})
        await c.execute(
            "insert into ops.outbox(topic, payload) values ('incident.changed', %s)",
            (Jsonb({"incident": str(incident), "status": status, "cause": cause, "audit": {"seq": seq, "hash": head}}),),
        )


async def approve(incident: UUID, action: str, params: dict[str, Any], who: str) -> dict:
    async with pool.connection() as c:
        r = await (
            await rows(c).execute(
                """insert into ops.approval(incident_id, action, params, digest, approver)
                   values (%s, %s, %s, %s, %s) returning id, digest, expires_at""",
                (incident, action, Jsonb(params), digest(incident, action, params), who),
            )
        ).fetchone()
        await audit(c, who, "action.approved", {"incident": str(incident), "action": action, "params": params, "digest": r["digest"]})
        return r


class NoApproval(PermissionError):
    pass


async def take_approval(approval: UUID) -> dict:
    """승인을 사용 처리한다. SQL 한 문장으로 확인과 표시를 함께 하므로 요청 두 개가 겹쳐도 하나만 통과한다(R08)"""
    async with pool.connection() as c:
        r = await (
            await rows(c).execute(
                "update ops.approval set used_at = now() where id = %s and used_at is null and expires_at > now() returning *", (approval,)
            )
        ).fetchone()
        if r is None:
            old = await (
                await rows(c).execute("select used_at, expires_at < now() as late from ops.approval where id = %s", (approval,))
            ).fetchone()
            late = "이미 사용한 승인입니다" if old and old["used_at"] else "10분이 지나 만료된 승인입니다"
            why = late if old else "존재하지 않는 승인입니다"
            await audit(c, "assistant", "action.refused", {"approval": str(approval), "why": why})
        elif r["digest"] != digest(r["incident_id"], r["action"], r["params"]):
            await audit(c, "assistant", "action.refused", {"approval": str(approval), "why": "승인 후 내용이 변경됨"})
            why, r = "승인한 뒤 내용이 바뀌었습니다", None
    if r is None:
        raise NoApproval(why)
    return r


async def start_run(approval: UUID) -> int:
    async with pool.connection() as c:
        return (await (await c.execute("insert into ops.action_run(approval_id) values (%s) returning id", (approval,))).fetchone())[0]


async def end_run(run: int, outcome: str, rolled_back: bool, detail: dict[str, Any]) -> None:
    async with pool.connection() as c:
        await c.execute(
            "update ops.action_run set finished_at = now(), outcome = %s, rolled_back = %s, detail = %s where id = %s",
            (outcome, rolled_back, Jsonb(mask_all(detail)), run),
        )
        await audit(c, "assistant", "action.finished", {"run": run, "outcome": outcome, "rolled_back": rolled_back})


async def close_cut_off() -> int:
    """서버가 도중에 종료돼 마무리되지 않은 사건을 닫는다. 조치 중이었다면 롤백 함수도 함께 사라졌으므로 사람이 확인해야 한다"""
    async with pool.connection() as c:
        r = await (
            await c.execute(
                """update ops.incident set status = 'gave_up', closed_at = now()
                   where status in ('open', 'fixing') and opened_at < now() - interval '5 minutes' returning id, cause"""
            )
        ).fetchall()
        for iid, cause in r:
            await audit(c, "assistant", "incident.cut_off", {"incident": str(iid), "cause": cause})
    return len(r)


async def verify_audit() -> dict | None:
    async with pool.connection() as c:
        return await (await rows(c).execute("select * from ops.audit_verify()")).fetchone()
