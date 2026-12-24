"""보호 장치: 마스킹, SQL 검증, 서킷 브레이커, 조치 목록."""

import asyncio
import json

import httpx
import pytest

from triage import actions, config, fix, llm, probes
from triage.causes import judge
from triage.llm import Breaker
from triage.mask import HIDE, mask, mask_all
from triage.models import Evidence, Finding, ProbeCall
from triage.sqlguard import Blocked, guard

LEAKS = {
    "postgresql://shop:Tr0ub4dor@db:5432/shop": "Tr0ub4dor",
    "Server=db;User=sa;Password=Pa55w.rd!;": "Pa55w.rd!",
    'api_key: "a1b2c3d4e5f6"': "a1b2c3d4e5f6",
    "Authorization: Bearer abcdefghijklmnop1234": "abcdefghijklmnop1234",
    "https://x.blob.core.windows.net/a?sv=2024&sig=Zm9vYmFyYmF6cXV4": "Zm9vYmFyYmF6cXV4",
    "비밀번호: 봄날의산책7": "봄날의산책7",
    "DefaultEndpointsProtocol=https;AccountName=a;AccountKey=ZmFrZS1zdG9yYWdlLWtleS1mb3ItdGVzdHMtb25seS0wMDAwMDAwMA==": "ZmFrZS1zdG9yYWdl",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3In0.abcDEF12345": "eyJhbGci",
    "담당자 010-1234-5678": "1234-5678",
    "문의 someone@example.com": "someone@",
}


@pytest.mark.parametrize("text,secret", LEAKS.items())
def test_mask_hides(text, secret):
    out = mask(text)
    assert secret not in out and mask(out) == out  # 두 번 적용해도 결과가 같다


def test_mask_keeps_what_people_need():
    for s in [
        "db:5432 connection refused",
        "SQLSTATE 28P01",
        "password authentication failed for user",
        "주문 77번이 503",
        "토큰 수 1,414개",
    ]:
        assert mask(s) == s


def test_mask_goes_into_nested_values():
    out = mask_all({"a": [{"password": "x9", "note": "sig 없음"}], "db_secret": "짧", "n": 3})
    assert out == {"a": [{"password": HIDE, "note": "sig 없음"}], "db_secret": HIDE, "n": 3}


BAD_SQL = [
    "delete from incidents",
    "select 1; drop table incidents",
    "update incidents set cause = 'x'",
    "insert into actions values (1)",
    "truncate incidents",
    "drop view incidents",
    "select * from ops.incident",
    "select * from ops.audit",
    "select * from pg_shadow",
    "select * from information_schema.tables",
    "select pg_sleep(60)",
    "select pg_read_file('/etc/passwd')",
    "with x as (delete from incidents returning *) select * from x",
    "select * into t2 from incidents",
    "copy incidents to '/tmp/x'",
    "select * from incidents for update",
    "explain analyze select 1",
    "select set_config('statement_timeout', '0', false)",
    "select * from dblink('host=x', 'select 1') as t(a int)",
    "select query_to_xml('select * from ops.audit', true, true, '')",
    "vacuum",
    "이건 SQL이 아니다",
]


@pytest.mark.parametrize("sql", BAD_SQL)
def test_guard_blocks(sql):
    with pytest.raises(Blocked):
        guard(sql)


def test_guard_allows_and_limits():
    out = guard("""with t as (select cause, count(*) n from incidents group by cause)
                   select * from t union all select 'x', 0 order by 2 desc limit 100000""")
    assert out.lower().endswith("limit 200")
    assert "incidents" in guard("select avg(took_ms) from stats.probe_runs p join incidents i on i.id = p.incident_id")


def test_breaker_opens_after_three_and_tries_once():
    now = [0.0]
    b = Breaker(clock=lambda: now[0])
    for _ in range(3):
        assert b.allow()
        b.done(False)
    assert b.state == "open" and not b.allow()
    now[0] = 31
    assert b.allow() and not b.allow()  # 시험 호출은 한 번에 하나만
    b.done(False)
    assert b.state == "open"
    now[0] = 62
    assert b.allow()
    b.done(True)
    assert b.state == "closed" and b.allow()


def test_breaker_forgets_scattered_failures():
    b = Breaker()
    for ok in (False, False, True, False, False):
        b.allow()
        b.done(ok)
    assert b.state == "closed"


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    (tmp_path / "wiring.json").write_text(
        json.dumps({"api": {"host": "api.shop.invalid", "port": 18088, "origins": []}, "edge": {"timeout_ms": 800}})
    )
    monkeypatch.setattr(config, "RUNTIME", tmp_path)
    return tmp_path


async def test_fix_and_undo_restore_the_exact_file(runtime):
    f = runtime / "wiring.json"
    before = f.read_text()
    undo = await actions.restore_host({"service": "api"})
    assert json.loads(f.read_text())["api"] == {"host": "localhost", "port": 18088, "origins": []}  # 다른 값은 바꾸지 않는다
    await undo()
    assert f.read_text() == before


async def test_only_the_listed_origin_can_be_allowed(runtime):
    with pytest.raises(PermissionError):
        await actions.allow_origin({"service": "api", "origin": "https://evil.example"})
    await actions.allow_origin({"service": "api", "origin": "http://127.0.0.1:5173"})
    assert json.loads((runtime / "wiring.json").read_text())["api"]["origins"] == ["http://127.0.0.1:5173"]


async def test_timeout_has_a_ceiling(runtime):
    await actions.raise_gateway_timeout({"service": "edge", "need_ms": 1212})
    assert json.loads((runtime / "wiring.json").read_text())["edge"]["timeout_ms"] == 1900
    await actions.raise_gateway_timeout({"service": "edge", "need_ms": 99_000})
    assert json.loads((runtime / "wiring.json").read_text())["edge"]["timeout_ms"] == 10_000


def test_no_proposal_unless_sure():
    f = Finding(cause="service_down", confidence="유력", evidence=[1], note="", params={"service": "api"})
    assert actions.propose("i", f) is None
    p = actions.propose("i", f.model_copy(update={"confidence": "확실"}))
    assert p.action == "start_service" and len(p.digest) == 64
    assert actions.propose("다른 사건", f.model_copy(update={"confidence": "확실"})).digest != p.digest


def test_every_cause_points_at_a_real_action():
    from triage.causes import CAUSES

    assert {c.action for c in CAUSES.values() if c.action} <= set(actions.ACTIONS)


def test_no_proposal_when_it_cannot_run_here(tmp_path, monkeypatch):
    """배포 이미지에는 lab도 설정 파일도 없다. 실행하지 못할 조치에 승인을 받게 하지 않는다"""
    monkeypatch.setattr(config, "RUNTIME", tmp_path)
    monkeypatch.setattr(actions, "find_spec", lambda _: None)
    sure = lambda cause, **params: Finding(cause=cause, confidence="확실", evidence=[1], note="", params=params)
    assert actions.propose("i", sure("service_down", service="api")) is None
    assert actions.propose("i", sure("db_auth", service="db")) is None
    assert actions.propose("i", sure("gateway_timeout_short", service="edge", need_ms=1200)) is None
    assert actions.propose("i", sure("db_slow_no_index", service="db", table="orders", columns=["customer_id"])).action == "create_index"


async def test_missing_service_secret_is_not_an_auth_failure(tmp_path, monkeypatch):
    """시크릿을 읽을 수 없는 환경에서 빈 비밀번호로 접속하면 멀쩡한 서비스를 인증 실패로 판정한다"""
    monkeypatch.setattr(config, "RUNTIME", tmp_path)
    monkeypatch.setenv("TRIAGE_DSN_PROBE", "postgresql://nobody@127.0.0.1:9/none")
    e = await probes.run(ProbeCall(probe="db_check", target="db"))
    assert e.ok and e.result["connect"] == "skipped" and e.result["status_error"] == "refused"
    assert judge([e.model_copy(update={"id": 1})], config.catalog()) == []


async def test_same_probe_runs_once_for_a_crowd(monkeypatch):
    """20명이 한꺼번에 신고해도 대상에는 같은 점검을 한 번만 보낸다. 끝난 뒤에 온 요청은 새로 측정한다"""
    ran: list[ProbeCall] = []

    async def slow(call):
        ran.append(call)
        await asyncio.sleep(0.02)
        return {"path": call.path, "status": 200}

    monkeypatch.setitem(probes.PROBES, "http_check", slow)
    call = lambda path: ProbeCall(probe="http_check", target="api", path=path)
    got = await asyncio.gather(*(probes.shared(call("/orders" if i % 2 else "/report")) for i in range(20)))
    assert len(ran) == 2 and all(e.ok for e in got) and len({id(e) for e in got}) == 20  # 증거 번호는 사건마다 따로 붙는다
    await probes.shared(call("/orders"))
    assert len(ran) == 3 and not probes.flying


async def test_one_person_leaving_does_not_cancel_the_others(monkeypatch):
    async def slow(call):
        await asyncio.sleep(0.03)
        return {"resolved": True}

    monkeypatch.setitem(probes.PROBES, "name_check", slow)
    a, b = (asyncio.create_task(probes.shared(ProbeCall(probe="name_check", target="api"))) for _ in range(2))
    await asyncio.sleep(0.01)
    a.cancel()
    assert (await b).ok


async def test_crowd_does_not_open_the_breaker(fake_model, monkeypatch):
    """대기열이 가득 차면 모델을 부르지 않는다. 고장이 아니므로 서킷 브레이커도 그대로다"""
    seen, _ = fake_model
    from triage.honest import Told

    got = await asyncio.gather(*(llm.ask(Told, "", "") for _ in range(6)), return_exceptions=True)
    assert sum(isinstance(x, Told) for x in got) == len(seen) == llm.MAX_BUSY
    assert all("몰려" in str(x) for x in got if isinstance(x, llm.ModelDown)) and llm.breaker.n == 0 and llm.busy == 0


def test_half_measured_database_is_not_better():
    """상태를 조회하지 못했으면 잠금이 사라졌는지 알 수 없다. 인증은 접속만으로 알 수 있다"""
    e = Evidence(id=9, probe="db_check", target="db", ok=True, result={"connect": "ok", "status_error": "too_many"})
    was = lambda cause: Finding(cause=cause, confidence="확실", evidence=[1], note="")
    assert not fix.better(was("db_lock_wait"), {("db_check", "db")}, [e], [])
    assert fix.better(was("db_auth"), {("db_check", "db")}, [e], [])


async def test_first_answer_survives_a_failed_preflight(monkeypatch):
    """500을 반환하고 연결을 끊는 서버. 이어서 보낸 사전 요청이 실패해도 500이라는 결과는 남아야 한다"""

    async def rude(r, w):
        if (await r.readline()).startswith(b"GET"):
            w.write(b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 0\r\n\r\n")
            await w.drain()
        w.close()

    s = await asyncio.start_server(rude, "127.0.0.1", 0)
    monkeypatch.setattr(probes, "wiring", lambda _: {"host": "127.0.0.1", "port": s.sockets[0].getsockname()[1]})
    e = await probes.run(ProbeCall(probe="http_check", target="api", path="/orders", origin="https://shop.example"))
    s.close()
    assert e.ok and e.result["status"] == 500 and "cors" not in e.result and e.result["cors_error"]


async def test_why_the_model_is_silent_is_readable(monkeypatch):
    """화면에 코드 이름(ConnectError) 대신 이유를 적는다"""
    from triage.honest import Told

    monkeypatch.setattr(llm.config, "OLLAMA", "http://127.0.0.1:9")
    monkeypatch.setattr(llm, "breaker", llm.Breaker())
    with pytest.raises(llm.ModelDown, match="서버에 연결할 수 없음"):
        await llm.ask(Told, "", "")
    assert llm.why(httpx.ReadTimeout(""), 12.0) == "12초 안에 끝나지 않음"
