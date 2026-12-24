"""승인된 조치를 실행하고, 같은 점검을 다시 실행해 나아졌는지 확인하고, 아니면 롤백한다(R09)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from . import config, probes, store
from .actions import ACTIONS, propose
from .causes import NEED_STATUS, ORDER, judge
from .models import Evidence, Finding, ProbeCall, Proposal

LIMIT_S = 30.0


async def load(incident: UUID | str, round_: int = 1) -> list[Evidence]:
    async with store.pool.connection() as c:
        rows = await (
            await store.rows(c).execute(
                "select id, round, probe, target, ok, result, took_ms from ops.evidence where incident_id = %s and round = %s order by id",
                (incident, round_),
            )
        ).fetchall()
    return [Evidence(**r) for r in rows]


async def current_proposal(incident: UUID | str) -> tuple[Finding, Proposal] | None:
    """저장된 증거로 제안을 다시 계산한다. 화면이 보낸 내용을 신뢰하지 않기 위해서다"""
    f = judge(await load(incident), config.catalog())
    p = propose(incident, f[0]) if f else None
    return (f[0], p) if p else None


def calls_of(ev: list[Evidence]) -> list[ProbeCall]:
    return [
        ProbeCall(probe=e.probe, target=e.target, path=e.result.get("path"), origin=(e.result.get("cors") or {}).get("origin")) for e in ev
    ]


def better(was: Finding, seen: set[tuple[str, str]], ev: list[Evidence], now: list[Finding]) -> bool:
    """나아졌다고 판단하려면 세 조건을 모두 만족해야 한다.

    원인을 찾았던 점검이 이번에도 끝까지 실행됐고(측정하지 못한 것을 나아진 것으로 치지 않는다),
    그 원인이 사라졌고, 더 앞 계층에 새로 막힌 곳이 없다."""
    ran = {(e.probe, e.target) for e in ev if e.ok and not (was.cause in NEED_STATUS and e.missed)}
    return seen <= ran and not any(f.cause == was.cause or (f.confidence == "확실" and ORDER[f.cause] < ORDER[was.cause]) for f in now)


async def run(approval: UUID) -> AsyncIterator[dict[str, Any]]:
    a = await store.take_approval(approval)  # 승인이 없거나 만료됐으면 여기서 멈춘다
    incident, t0 = a["incident_id"], time.monotonic()
    before = await load(incident)
    was = judge(before, config.catalog())[0]
    seen = {(e.probe, e.target) for e in before if e.id in was.evidence}
    await store.finish(incident, "fixing")
    rid = await store.start_run(approval)
    yield {"kind": "fixing", "action": a["action"], "title": ACTIONS[a["action"]].title}
    undo = None
    try:
        undo = await ACTIONS[a["action"]].run(a["params"])
    except Exception as e:
        await store.end_run(rid, "failed", False, {"error": f"{type(e).__name__}: {e}"[:200]})
        await store.finish(incident, "diagnosed")
        yield {"kind": "failed", "why": str(e)[:200]}
        return
    yield {"kind": "applied"}
    n, now = 1, []
    while time.monotonic() - t0 < LIMIT_S:
        await asyncio.sleep(min(1.0 * n, 4))
        n += 1
        ev = await store.add_evidence(incident, list(await asyncio.gather(*(probes.run(c, n) for c in calls_of(before)))))
        now = judge(ev, config.catalog())
        ok = better(was, seen, ev, now)
        seen_now = [{"probe": e.probe, "target": e.target, "ok": e.ok, "result": e.result, "took_ms": e.took_ms, "id": e.id} for e in ev]
        yield {"kind": "recheck", "round": n, "ok": ok, "left": [f.cause for f in now], "evidence": seen_now}
        if ok:
            left = [f.cause for f in now if f.confidence == "확실"]
            await store.end_run(rid, "better", False, {"rounds": n - 1, "left": left, "seconds": round(time.monotonic() - t0, 1)})
            await store.finish(incident, "diagnosed" if left else "resolved")
            # 이 원인은 사라졌어도 다른 원인이 남아 있으면 해결됐다고 하지 않는다
            yield {"kind": "next" if left else "resolved", "left": left, "seconds": round(time.monotonic() - t0, 1)}
            return
    if undo:
        await undo()
    await store.end_run(rid, "not_better", bool(undo), {"left": [f.cause for f in now], "seconds": round(time.monotonic() - t0, 1)})
    await store.finish(incident, "rolled_back")
    yield {"kind": "rolled_back", "undone": bool(undo), "left": [f.cause for f in now]}
