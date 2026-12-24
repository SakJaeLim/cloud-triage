"""읽기 전용 점검 다섯 가지.

셸을 실행하지 않고, 대상은 카탈로그에 있는 이름만 받는다. 점검 자체가 실패한 것(ok=False)과
점검은 됐지만 결과가 나쁜 것(ok=True, result에 기록)을 구분해 반환한다. 섞이면 원인을 잘못 판정한다.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import socket
import time
from typing import Any

import httpx
import psycopg
from psycopg.rows import dict_row

from . import config
from .mask import mask, mask_all
from .models import Evidence, ProbeCall

CONNECT_S = 2.0  # 연결 거절은 1ms 안에 온다. 2초 동안 응답이 없으면 패킷이 버려진 것으로 본다
PROBE_S = 8.0  # 점검 하나의 최대 실행 시간


def wiring(target: str) -> dict:
    """카탈로그의 기준값 위에 호출하는 쪽이 실제로 쓰는 값을 덮어쓴다. 둘이 다르면 그것이 단서다"""
    svc = config.catalog()["services"][target]
    real = {}
    f = config.RUNTIME / "wiring.json"
    if f.exists():
        real = json.loads(f.read_text(encoding="utf-8")).get(target, {})
    return {**svc, **real}


async def resolve(host: str, port: int) -> tuple[bool, str | None]:
    try:
        info = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM), CONNECT_S)
        return True, info[0][4][0]
    except (socket.gaierror, TimeoutError):
        return False, None


async def name_check(call: ProbeCall) -> dict[str, Any]:
    w = wiring(call.target)
    ok, ip = await resolve(w["host"], w["port"])
    return {"host": w["host"], "resolved": ok, "ip": ip}


async def port_check(call: ProbeCall) -> dict[str, Any]:
    w = wiring(call.target)
    r: dict[str, Any] = {"host": w["host"], "port": w["port"]}
    ok, _ = await resolve(w["host"], w["port"])
    r["resolved"] = ok
    t = time.perf_counter()
    if not ok:
        return {**r, "result": "unresolved", "ms": 0}
    try:
        _, wr = await asyncio.wait_for(asyncio.open_connection(w["host"], w["port"]), CONNECT_S)
        wr.close()
        res = "open"
    except ConnectionRefusedError:
        res = "refused"
    except TimeoutError:
        res = "timeout"
    except OSError as e:
        res = "timeout" if e.errno in (60, 64, 65, 110, 113) else "refused"
    return {**r, "result": res, "ms": round((time.perf_counter() - t) * 1000)}


async def http_check(call: ProbeCall) -> dict[str, Any]:
    """게이트웨이를 거친 요청(edge)과 직접 보낸 요청(direct)을 같은 경로로 측정해 비교할 수 있게 한다"""
    cat = config.catalog()
    svc, w = cat["services"][call.target], wiring(call.target)
    path = call.path or svc.get("health", "/")
    via = "edge" if svc["kind"] == "gateway" else "direct"
    r: dict[str, Any] = {"via": via, "path": path}
    base = f"http://{w['host']}:{w['port']}"
    async with httpx.AsyncClient(timeout=httpx.Timeout(PROBE_S - 1, connect=CONNECT_S), follow_redirects=False) as c:
        t = time.perf_counter()
        try:
            res = await c.get(base + path, headers={"Connection": "close"})  # 아래 사전 요청은 새 연결로 보낸다
            r |= {"status": res.status_code, "body": mask(res.text[:300])}
        except httpx.HTTPError as e:
            r |= {"status": None, "error": type(e).__name__}
        r["ms"] = round((time.perf_counter() - t) * 1000)
        if call.origin and r["status"]:
            try:  # 사전 요청이 실패해도 앞에서 받은 응답은 결과로 남긴다
                pre = await c.options(base + path, headers={"Origin": call.origin, "Access-Control-Request-Method": "GET"})
                allow = pre.headers.get("access-control-allow-origin")
                r["cors"] = {"origin": call.origin, "allow": allow, "ok": allow in ("*", call.origin)}
            except httpx.HTTPError as e:
                r["cors_error"] = type(e).__name__
    return r


async def kubectl(*args: str) -> dict:
    """허용한 읽기 명령만 실행한다. 문자열을 이어 붙이지 않고 인자를 따로 넘겨 명령 삽입을 막는다"""
    if args[0] not in ("get", "version"):
        raise PermissionError(f"읽기 명령이 아닙니다: {args[0]}")
    p = await asyncio.create_subprocess_exec(
        "kubectl", *config.kube("probe"), *args, "-o", "json", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await asyncio.wait_for(p.communicate(), PROBE_S - 1)
    if p.returncode:
        raise RuntimeError(mask(err.decode()[:200]))
    return json.loads(out)


def read_pods(pods: dict, slices: dict, svc: dict, events: dict, now: dt.datetime | None = None) -> dict[str, Any]:
    """kubectl이 반환한 JSON에서 판정에 쓰는 값만 추린다. 삭제된 파드의 이벤트도 한 시간쯤 남으므로 현재 있는 파드의 것만 본다"""
    out, now = [], now or dt.datetime.now(dt.UTC)
    for p in pods["items"]:
        for c in p.get("status", {}).get("containerStatuses", []):
            spec = next((s for s in p["spec"]["containers"] if s["name"] == c["name"]), {})
            out.append(
                {
                    "name": p["metadata"]["name"],
                    "phase": p["status"].get("phase"),
                    "ready": c.get("ready", False),
                    "restarts": c.get("restartCount", 0),
                    "waiting": c.get("state", {}).get("waiting", {}).get("reason"),
                    "last_exit": c.get("lastState", {}).get("terminated", {}).get("reason"),
                    "image": c.get("image"),
                    "mem_limit": spec.get("resources", {}).get("limits", {}).get("memory"),
                    "up_s": round((now - dt.datetime.fromisoformat(up)).total_seconds())
                    if (up := c.get("state", {}).get("running", {}).get("startedAt"))
                    else None,
                }
            )
    n = sum(1 for s in slices["items"] for e in (s.get("endpoints") or []) if e.get("conditions", {}).get("ready", True))
    alive = {p["metadata"]["name"] for p in pods["items"]}
    mine = [e for e in events["items"] if e.get("involvedObject", {}).get("name") in alive]
    ev = [
        f"{e.get('reason')}: {mask(e.get('message', ''))[:160]}"
        for e in sorted(mine, key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "")[-8:]
    ]
    want = svc["spec"].get("selector") or {}
    have = next((p["metadata"].get("labels") or {} for p in pods["items"]), {})
    return {"pods": out, "endpoints": n, "selector": want, "labels": {k: have.get(k) for k in want}, "events": ev}


async def workload_check(call: ProbeCall) -> dict[str, Any]:
    svc = config.catalog()["services"][call.target]
    ns, app = svc["namespace"], svc["deployment"]
    pods, slices, s, ev = await asyncio.gather(
        kubectl("get", "pods", "-n", ns, "-l", f"app.kubernetes.io/instance={app}"),
        kubectl("get", "endpointslices", "-n", ns, "-l", f"kubernetes.io/service-name={svc['service']}"),
        kubectl("get", "service", svc["service"], "-n", ns),
        kubectl("get", "events", "-n", ns),
    )
    return read_pods(pods, slices, s, ev)


SLOW = """
select s.query, s.calls, s.mean_exec_time as mean_ms, s.rows
from pg_stat_statements s join pg_database d on d.oid = s.dbid
where d.datname = %s and s.query ilike 'select%%' and s.calls > 0
  and s.userid <> (select oid from pg_roles where rolname = current_user)  -- 점검 계정이 실행한 쿼리는 제외한다
order by s.total_exec_time desc limit 5"""
BLOCKED = """
select a.pid, (pg_blocking_pids(a.pid))[1] as blocker, extract(epoch from now() - a.query_start)::int as seconds
from pg_stat_activity a where cardinality(pg_blocking_pids(a.pid)) > 0 order by seconds desc limit 5"""
CONNS = """
select count(*) filter (where backend_type = 'client backend' and usename <> current_user) as used,  -- 점검 계정은 예약된 연결을 쓴다
       count(*) filter (where state like 'idle%%' and backend_type = 'client backend' and usename <> current_user) as idle,
       current_setting('max_connections')::int as max,
       current_setting('superuser_reserved_connections')::int + current_setting('reserved_connections')::int as reserved
from pg_stat_activity"""
TABLES = """
select relname, seq_scan, seq_tup_read, idx_scan, n_live_tup from pg_stat_user_tables order by seq_tup_read desc limit 5"""


def why_refused(e: psycopg.OperationalError) -> tuple[str, str | None]:
    s = getattr(e, "sqlstate", None) or ""
    t = str(e)
    if s == "28P01" or "password authentication failed" in t:
        return "auth", "28P01"
    if s == "53300" or "too many clients" in t or "remaining connection slots" in t or "too many connections" in t:
        return "too_many", "53300"
    if "refused" in t:
        return "refused", None
    return "timeout" if "timeout" in t else "error", s or None


async def db_check(call: ProbeCall) -> dict[str, Any]:
    """두 번 접속한다. 한 번은 서비스 계정으로(인증 확인), 한 번은 점검 계정으로(상태 조회).
    서비스의 시크릿을 읽을 수 없는 환경에서는 인증 확인을 생략한다. 빈 비밀번호로 접속하면 인증 실패로 잘못 판정한다"""
    w, password = wiring(call.target), service_secret(call.target)
    r: dict[str, Any] = {"connect": "ok" if password is not None else "skipped", "sqlstate": None}
    try:
        if password is not None:
            async with await psycopg.AsyncConnection.connect(
                host=w["host"],
                port=w["port"],
                dbname=w["database"],
                user=w.get("user", "shop_api"),
                password=password,
                connect_timeout=2,
            ) as c:
                await c.execute("select 1")
    except psycopg.OperationalError as e:
        r["connect"], r["sqlstate"] = why_refused(e)
        if r["connect"] == "error":  # 아는 유형이 아니면 데이터베이스가 보낸 문장을 남긴다. 원인을 못 찾았을 때 사람이 볼 단서다
            r["reason"] = mask(re.split(r"FATAL:\s*", str(e).strip())[-1])[:120]
    if r["connect"] in ("refused", "timeout"):
        return r
    try:
        async with await psycopg.AsyncConnection.connect(config.dsn("probe"), connect_timeout=2, row_factory=dict_row) as c:
            r["connections"] = await (await c.execute(CONNS)).fetchone()
            r["blocked"] = await (await c.execute(BLOCKED)).fetchall()
            tables = {t["relname"]: t for t in await (await c.execute(TABLES)).fetchall()}
            slow = []
            for q in await (await c.execute(SLOW, (w["database"],))).fetchall():
                slow.append({**q, "query": mask(q["query"])[:200], **await plan_of(c, q["query"], tables)})
            r["slow"] = slow
    except psycopg.OperationalError as e:
        r["status_error"] = why_refused(e)[0]
    return r


async def plan_of(c: psycopg.AsyncConnection, query: str, tables: dict) -> dict[str, Any]:
    """$1 같은 매개변수가 있는 쿼리도 실제로 실행하지 않고 계획만 확인한다(GENERIC_PLAN)"""
    try:
        async with c.transaction(force_rollback=True):
            row = await (await c.execute("explain (generic_plan, format json) " + query, prepare=False)).fetchone()
    except psycopg.Error:
        return {"seq_scan": False}
    node = next(iter(row.values()))[0]["Plan"]
    stack, scan = [node], None
    while stack:
        n = stack.pop()
        # 테이블 전체를 스캔하거나, 정렬 때문에 다른 인덱스를 순서대로 읽으면서 행을 버리는 경우. 둘 다 조건 열에 인덱스가 없다는 뜻이다
        if n.get("Filter") and (n["Node Type"] == "Seq Scan" or (n["Node Type"].startswith("Index") and not n.get("Index Cond"))):
            scan = n
        stack += n.get("Plans", [])
    if not scan:
        return {"seq_scan": False}
    cols = list(dict.fromkeys(re.findall(r"\(\(?(\w+)\)?(?:::\w+)? (?:=|<|>|<=|>=|~~)", scan["Filter"])))
    return {
        "seq_scan": True,
        "node": scan["Node Type"],
        "table": scan["Relation Name"],
        "filter_columns": cols,
        "rows_read": tables.get(scan["Relation Name"], {}).get("n_live_tup", 0),
        "rows_kept": scan.get("Plan Rows", 0),
    }


def service_secret(target: str) -> str | None:
    """서비스가 읽는 시크릿 파일에서 그대로 읽는다. 값은 어디에도 기록하지 않는다. 파일이 없으면 None"""
    f = config.RUNTIME / "secrets" / f"{target}.txt"
    return f.read_text(encoding="utf-8").strip() if f.exists() else None


PROBES = {
    "name_check": name_check,
    "port_check": port_check,
    "http_check": http_check,
    "workload_check": workload_check,
    "db_check": db_check,
}


flying: dict[tuple, asyncio.Task[Evidence]] = {}


async def shared(call: ProbeCall) -> Evidence:
    """같은 점검이 이미 실행 중이면 그 결과를 함께 쓴다.

    여러 사람이 같은 장애를 한꺼번에 신고하면 점검끼리 대상을 느리게 만들어 판정이 틀어진다. 동시 20명에서 정답률이 60%로 떨어졌다.
    조치한 뒤의 재점검에는 쓰지 않는다. 조치 전에 시작한 측정이 섞이면 안 된다"""
    key = (call.probe, call.target, call.path, call.origin)
    if key not in flying:
        flying[key] = asyncio.create_task(run(call))
        flying[key].add_done_callback(lambda _: flying.pop(key, None))
    return (await asyncio.shield(flying[key])).model_copy()


async def run(call: ProbeCall, round_: int = 1) -> Evidence:
    """타임아웃을 걸고 실행한다. 실패해도 예외를 올리지 않고 실패로 기록한다(R05)"""
    if call.target not in config.catalog()["services"]:
        return Evidence(probe=call.probe, target=call.target, ok=False, round=round_, result={"error": "카탈로그에 없는 대상"})
    t = time.perf_counter()
    try:
        res, ok = await asyncio.wait_for(PROBES[call.probe](call), PROBE_S), True
    except TimeoutError:
        res, ok = {"error": f"{PROBE_S:.0f}초 안에 끝나지 않음"}, False
    except Exception as e:  # 점검 하나의 실패가 나머지를 멈추지 않게 한다
        res, ok = {"error": f"{type(e).__name__}: {mask(str(e))[:160]}"}, False
    return Evidence(
        probe=call.probe, target=call.target, ok=ok, round=round_, result=mask_all(res), took_ms=round((time.perf_counter() - t) * 1000)
    )
