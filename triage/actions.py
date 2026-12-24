"""조치 목록. 여기에 없는 작업은 승인을 받아도 실행하지 못한다.

조치마다 네 가지를 정의한다: 변경 내용, 롤백 방법, 필요한 인자, 실행 함수.
인자 값은 모두 카탈로그(catalog.yaml)나 증거에서 온다. 모델이 쓴 문자열은 들어가지 않는다.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from importlib.util import find_spec
from typing import Any

import psycopg
from psycopg import sql

from . import config
from .models import Finding, Proposal
from .store import digest

Undo = Callable[[], Awaitable[None]]
Do = Callable[[dict[str, Any]], Awaitable[Undo | None]]


@dataclass(frozen=True)
class Action:
    title: str
    effect: str
    undo: str
    keys: tuple[str, ...]
    run: Do


def svc(name: str) -> dict:
    return config.catalog()["services"][name]


# ── 설정 파일 변경 ──
def rewire(name: str, **vals) -> Undo:
    """호출하는 쪽의 설정을 바꾸고, 직전 값으로 되돌리는 함수를 반환한다"""
    f = config.RUNTIME / "wiring.json"
    before = f.read_text(encoding="utf-8")
    d = json.loads(before)
    d.setdefault(name, {}).update(vals)
    write(f, json.dumps(d, ensure_ascii=False, indent=1))

    async def undo():
        write(f, before)

    return undo


def write(f, text: str) -> None:
    """임시 파일에 다 쓴 다음 이름을 바꾼다. 읽는 쪽이 쓰다 만 파일을 보지 않는다"""
    t = f.with_suffix(".tmp")
    t.write_text(text, encoding="utf-8")
    t.replace(f)


async def restore_host(p):
    return rewire(p["service"], host=svc(p["service"])["host"])


async def restore_port(p):
    return rewire(p["service"], port=svc(p["service"])["port"])


async def raise_gateway_timeout(p):
    want = min(10_000, math.ceil(p["need_ms"] * 1.5 / 100) * 100)
    return rewire(p["service"], timeout_ms=want)


async def allow_origin(p):
    ok = svc(p["service"])["allowed_origin"]
    if p["origin"] != ok:
        raise PermissionError(f"카탈로그에 없는 출처입니다. 허용할 수 있는 출처는 {ok} 하나입니다")
    return rewire(p["service"], origins=[ok])


async def restore_db_secret(p):
    d = config.RUNTIME / "secrets"
    now, prev = d / f"{p['service']}.txt", d / f"{p['service']}.prev"
    if not prev.exists():
        raise RuntimeError("되돌릴 직전 버전이 없습니다")
    before = now.read_text(encoding="utf-8")
    write(now, prev.read_text(encoding="utf-8"))

    async def undo():
        write(now, before)

    return undo


# ── 프로세스 ──
async def start_service(p):
    from lab import ctl

    await asyncio.to_thread(ctl.start, p["service"])

    async def undo():
        await asyncio.to_thread(ctl.stop, p["service"])

    return undo


# ── 데이터베이스 ──
async def runner() -> psycopg.AsyncConnection:
    return await psycopg.AsyncConnection.connect(config.dsn("runner"), autocommit=True, connect_timeout=2)


async def end_idle_sessions(p):
    """유휴 상태인 앱 세션만 오래된 순서로 절반까지 종료한다. 쿼리를 실행 중인 세션과 점검 계정은 건드리지 않는다"""
    s = svc(p["service"])
    async with await runner() as c:
        ended = await c.execute(
            """select pg_terminate_backend(pid) from (
                 select pid from pg_stat_activity
                 where datname = %(db)s and usename = %(user)s and state like 'idle%%' and state_change < now() - interval '3 seconds'
                 order by state_change
                 limit (select greatest(5, count(*) / 2) from pg_stat_activity where datname = %(db)s)) s""",
            {"db": s["database"], "user": s.get("user", "shop_api")},
        )
        if not ended.rowcount:
            raise RuntimeError("3초 넘게 유휴 상태인 앱 세션이 없습니다")
    return None


async def end_blocking_session(p):
    """승인을 기다리는 동안 상황이 바뀌었을 수 있으므로, 아직 잠금을 잡고 있는지 다시 확인하고 종료한다"""
    async with await runner() as c:
        r = await (
            await c.execute("select exists(select 1 from pg_stat_activity where %s = any(pg_blocking_pids(pid)))", (p["pid"],))
        ).fetchone()
        if not r[0]:
            raise RuntimeError(f"{p['pid']}번 세션은 더 이상 다른 세션을 막고 있지 않습니다")
        await c.execute("select pg_terminate_backend(%s)", (p["pid"],))
    return None


async def create_index(p):
    """쓰기를 막지 않는 CONCURRENTLY로 만든다. 테이블과 열은 데이터베이스에 실제로 있는 이름만 쓴다"""
    s = svc(p["service"])
    async with await runner() as c:
        await c.execute(sql.SQL("set role {}").format(sql.Identifier(s["owner"])))  # 이 조치에서만 테이블 소유자 역할을 쓴다
        have = {
            r[0]
            for r in await (
                await c.execute(
                    "select column_name from information_schema.columns where table_schema = 'public' and table_name = %s", (p["table"],)
                )
            ).fetchall()
        }
        cols = [x for x in p["columns"] if x in have][:3]
        if not cols:
            raise RuntimeError("인덱스를 만들 열을 찾지 못했습니다")
        name = "ix_" + re.sub(r"\W", "_", f"{p['table']}_{'_'.join(cols)}")[:55]
        await c.execute(
            sql.SQL("create index concurrently if not exists {} on {} ({})").format(
                sql.Identifier(name), sql.Identifier("public", p["table"]), sql.SQL(", ").join(map(sql.Identifier, cols))
            )
        )
        await c.execute(sql.SQL("analyze {}").format(sql.Identifier("public", p["table"])))

    async def undo():
        async with await runner() as c:
            await c.execute(sql.SQL("set role {}").format(sql.Identifier(s["owner"])))
            await c.execute(sql.SQL("drop index concurrently if exists {}").format(sql.Identifier("public", name)))

    return undo


# ── 쿠버네티스 ──
async def kube(*args: str) -> str:
    p = await asyncio.create_subprocess_exec(
        "kubectl", *config.kube("runner"), *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await asyncio.wait_for(p.communicate(), 60)
    if p.returncode:
        raise RuntimeError(err.decode()[:200])
    return out.decode()


async def rollout_undo(p):
    s = svc(p["service"])
    await kube("rollout", "undo", f"deployment/{s['deployment']}", "-n", s["namespace"])
    return None


async def raise_memory_limit(p):
    """카탈로그에 등록한 최댓값까지만 올린다"""
    s = svc(p["service"])
    await kube("set", "resources", f"deployment/{s['deployment']}", "-n", s["namespace"], f"--limits=memory={s['memory_max']}")

    async def undo():
        await kube("rollout", "undo", f"deployment/{s['deployment']}", "-n", s["namespace"])

    return undo


async def apply_known(p):
    """저장소에 있는 매니페스트(infra/k8s)를 다시 적용한다. 수동으로 바꾼 값이 원래대로 돌아온다"""
    s = svc(p["service"])
    f = str(config.ROOT / s["manifest"])
    was = json.loads(await kube("get", "-n", s["namespace"], "-f", f, "-o", "json"))
    for x in was.get("items", [was]):
        x.pop("status", None)
        for k in ("resourceVersion", "uid", "creationTimestamp", "generation", "managedFields"):
            x["metadata"].pop(k, None)
    await kube("apply", "-n", s["namespace"], "-f", f)

    async def undo():
        t = config.RUNTIME / f"undo-{p['service']}.json"
        write(t, json.dumps(was, ensure_ascii=False))
        await kube("apply", "-n", s["namespace"], "-f", str(t))

    return undo


ACTIONS: dict[str, Action] = {
    "restore_host": Action(
        "호출 주소를 카탈로그 값으로 되돌리기",
        "게이트웨이가 호출하는 호스트 이름이 바뀝니다. 새 요청부터 적용됩니다.",
        "직전 호스트 이름으로 되돌립니다.",
        ("service",),
        restore_host,
    ),
    "restore_port": Action(
        "호출 포트를 카탈로그 값으로 되돌리기",
        "게이트웨이가 호출하는 포트가 바뀝니다. 새 요청부터 적용됩니다.",
        "직전 포트로 되돌립니다.",
        ("service",),
        restore_port,
    ),
    "start_service": Action("서비스 시작하기", "중지된 프로세스를 시작합니다.", "다시 중지합니다.", ("service",), start_service),
    "raise_gateway_timeout": Action(
        "게이트웨이 타임아웃 늘리기",
        "측정한 처리 시간의 1.5배로 늘립니다. 최대 10초입니다.",
        "직전 타임아웃으로 되돌립니다.",
        ("service", "need_ms"),
        raise_gateway_timeout,
    ),
    "allow_origin": Action(
        "프런트엔드 출처 허용하기",
        "카탈로그에 등록된 출처 하나만 허용합니다.",
        "직전 허용 목록으로 되돌립니다.",
        ("service", "origin"),
        allow_origin,
    ),
    "restore_db_secret": Action(
        "DB 비밀번호를 직전 버전으로 되돌리기",
        "서비스가 읽는 시크릿이 직전 버전으로 바뀝니다. 값은 화면에 표시하지 않습니다.",
        "현재 버전으로 다시 바꿉니다.",
        ("service",),
        restore_db_secret,
    ),
    "end_idle_sessions": Action(
        "유휴 DB 세션 종료하기",
        "3초 넘게 유휴 상태인 앱 세션을 오래된 순서로 절반까지 종료합니다.",
        "롤백할 내용이 없습니다. 앱이 필요할 때 다시 연결합니다.",
        ("service",),
        end_idle_sessions,
    ),
    "end_blocking_session": Action(
        "잠금을 잡은 세션 종료하기",
        "그 세션의 작업은 취소되고 커밋하지 않은 변경은 사라집니다.",
        "롤백할 수 없습니다. 취소된 작업은 다시 실행해야 합니다.",
        ("service", "pid"),
        end_blocking_session,
    ),
    "create_index": Action(
        "조건 열에 인덱스 만들기",
        "쓰기를 막지 않고 만듭니다(CONCURRENTLY). 만드는 동안 디스크와 CPU를 씁니다.",
        "만든 인덱스를 삭제합니다.",
        ("service", "table", "columns"),
        create_index,
    ),
    "rollout_undo": Action(
        "직전 배포로 롤백하기",
        "파드가 하나씩 직전 버전으로 교체됩니다.",
        "자동 롤백은 없습니다. 필요하면 새 버전을 다시 배포합니다.",
        ("service",),
        rollout_undo,
    ),
    "raise_memory_limit": Action(
        "메모리 제한 올리기",
        "카탈로그에 등록된 최댓값까지 올리고 파드를 새로 띄웁니다.",
        "직전 제한 값으로 되돌립니다.",
        ("service",),
        raise_memory_limit,
    ),
    "restore_selector": Action(
        "Service selector를 선언 값으로 되돌리기",
        "저장소에 있는 Service 매니페스트를 다시 적용합니다.",
        "적용하기 전 상태로 되돌립니다.",
        ("service",),
        apply_known,
    ),
}
WIRED = {"restore_host", "restore_port", "raise_gateway_timeout", "allow_origin"}  # 호출하는 쪽의 설정 파일을 바꾸는 조치


def available(name: str, params: dict[str, Any]) -> bool:
    """이 환경에서 실행할 수 있는 조치인가. 배포 이미지에는 lab이 없고, 설정과 시크릿 파일은 연결한 경우에만 있다"""
    if name == "start_service":
        return find_spec("lab") is not None
    if name == "restore_db_secret":
        return (config.RUNTIME / "secrets" / f"{params['service']}.prev").exists()
    return name not in WIRED or (config.RUNTIME / "wiring.json").exists()


def propose(incident, f: Finding) -> Proposal | None:
    """원인에 연결된 조치 하나를 제안한다. 확실하지 않거나 이 환경에서 실행할 수 없으면 제안하지 않는다"""
    from .causes import CAUSES

    name = f.action or CAUSES[f.cause].action
    if f.confidence != "확실" or name is None:
        return None
    a = ACTIONS[name]
    if any(k not in f.params for k in a.keys):
        return None
    params = {k: f.params[k] for k in a.keys}
    if not available(name, params):
        return None
    return Proposal(action=name, params=params, title=a.title, effect=a.effect, undo=a.undo, digest=digest(incident, name, params))
