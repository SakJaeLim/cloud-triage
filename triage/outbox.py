"""아웃박스에 쌓인 알림을 외부로 보낸다. 전송 표시를 하기 전에 종료되면 다시 보내므로, 받는 쪽은 id로 중복을 제거한다."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os

import httpx

from . import store

log = logging.getLogger("triage.outbox")
URL = os.environ.get("TRIAGE_WEBHOOK")


async def once(send) -> int:
    """전송할 때가 된 알림을 열 건까지 가져온다. 인스턴스가 여럿이어도 skip locked로 같은 알림을 중복해서 가져오지 않는다"""
    async with store.pool.connection() as c:
        rows = await (
            await store.rows(c).execute(
                """select id, topic, payload, tries from ops.outbox
                   where sent_at is null and next_try_at <= now() and tries < 8
                   order by created_at limit 10 for update skip locked"""
            )
        ).fetchall()
        for r in rows:
            try:
                await send(r)
                await c.execute("update ops.outbox set sent_at = now() where id = %s", (r["id"],))
            except Exception as e:  # 다음에 재시도한다. 간격은 두 배씩 늘린다
                await c.execute(
                    """update ops.outbox set tries = tries + 1, last_error = %s,
                       next_try_at = now() + make_interval(secs => %s) where id = %s""",
                    (type(e).__name__, 2 ** r["tries"], r["id"]),
                )
    return len(rows)


async def post(r: dict) -> None:
    if not URL:
        log.info("알림 %s %s", r["topic"], r["payload"])
        return
    async with httpx.AsyncClient(timeout=5) as c:
        (await c.post(URL, json=r["payload"], headers={"Idempotency-Key": str(r["id"])})).raise_for_status()


async def forever() -> None:
    while True:
        with contextlib.suppress(Exception):
            if await once(post):
                continue
        await asyncio.sleep(2)
