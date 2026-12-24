"""장애마다 진단하고, 제안한 조치를 승인해 실행하고, 고쳐졌는지 도우미를 거치지 않고 게이트웨이에 직접 요청해 확인한다.

사용법: python -m eval.fixes            쿠버네티스 장애 4가지는 tests/test_kube.py가 같은 방법으로 확인한다
"""

from __future__ import annotations

import asyncio
import time
from uuid import UUID

import httpx

from triage import fix, store
from triage.causes import CAUSES

from .common import config, ctl, diagnose, median, opened, save

PATHS = {"gateway_timeout_short": ("GET", "/report"), "db_lock_wait": ("POST", "/orders/1/ship")}


def ask(cause: str) -> str:
    """사용자의 요청을 흉내 낸다. 기다리는 시간은 5초까지다. 느려지는 장애는 다섯 번 요청해 중앙값을 쓴다"""
    method, path = PATHS.get(cause, ("GET", "/orders"))
    origin = config.catalog()["services"]["edge"]["allowed_origin"]
    took = []
    with httpx.Client(headers={"Origin": origin}, timeout=5) as c:
        for _ in range(5 if cause == "db_slow_no_index" else 1):
            t = time.perf_counter()
            try:
                r = c.request(method, ctl.EDGE + path)
            except httpx.TimeoutException:
                return f"{path} 5초 안에 응답 없음"
            took.append((time.perf_counter() - t) * 1000)
    if cause == "cors_blocked":
        return f"{path} {r.status_code}, 출처 허용 {'있음' if r.headers.get('access-control-allow-origin') == origin else '없음'}"
    return f"{path} {r.status_code}, {median(took):.0f}ms"


async def main() -> None:
    from lab import faults

    rows = []
    async with opened():
        for name, f in faults.FAULTS.items():
            await asyncio.to_thread(faults.clear)
            await asyncio.to_thread(f.inject)
            r = await diagnose(f.symptoms[0])
            before, p, end = await asyncio.to_thread(ask, name), r.get("proposal"), {}
            if p:
                a = await store.approve(UUID(r["incident"]), p.action, p.params, "당직자")
                end = [e async for e in fix.run(a["id"])][-1]
            rows.append(
                {
                    "장애": name,
                    "이름": CAUSES[name].title,
                    "판정": r["cause"],
                    "조치": p.title if p else None,
                    "전": before,
                    "후": await asyncio.to_thread(ask, name) if p else None,
                    "결과": end.get("kind", "조치 없음"),
                    "재점검까지_초": end.get("seconds"),
                }
            )
            print(*rows[-1].values(), sep=" | ", flush=True)
        await asyncio.to_thread(faults.clear)
    tried = [x for x in rows if x["조치"]]
    good = sum(x["결과"] == "resolved" for x in tried)
    save(
        "fixes",
        요약={
            "장애": len(rows),
            "조치를 제안한 장애": len(tried),
            "복구": f"{good}/{len(tried)}",
            "복구 비율": good / len(tried),
            "재점검까지 중앙값_초": median([x["재점검까지_초"] for x in tried if x["재점검까지_초"]]),
        },
        상세=rows,
    )


if __name__ == "__main__":
    asyncio.run(main())
