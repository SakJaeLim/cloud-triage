"""원인 판정 규칙: 증거를 직접 만들어 넣고 15가지 원인이 각각 판정되는지 확인한다. 서버와 데이터베이스가 필요 없다."""

import pytest

from triage.causes import CAUSES, ORDER, judge
from triage.models import Evidence

CAT = {
    "entry": "edge",
    "services": {
        "edge": {"kind": "gateway", "host": "localhost", "port": 18080},
        "api": {"kind": "http", "host": "localhost", "port": 18081},
        "db": {"kind": "postgres", "host": "localhost", "port": 15432},
    },
}


def ev(probe, target, i=1, ok=True, **r):
    return Evidence(id=i, probe=probe, target=target, ok=ok, result=r)


def http(target, i, via, path="/orders", **r):
    return ev("http_check", target, i, via=via, path=path, **r)


def db(**r):
    return ev(
        "db_check",
        "db",
        9,
        **{
            "connect": "ok",
            "sqlstate": None,
            "connections": {"used": 5, "idle": 2, "max": 40, "reserved": 7},
            "blocked": [],
            "slow": [],
            **r,
        },
    )


POD = {
    "name": "api-1",
    "phase": "Running",
    "ready": False,
    "restarts": 0,
    "waiting": None,
    "last_exit": None,
    "image": "api:1",
    "mem_limit": "64Mi",
    "up_s": 60,
}
SCAN = {"seq_scan": True, "table": "orders", "filter_columns": ["customer_id"], "rows_read": 1_500_000, "rows_kept": 30, "mean_ms": 180.0}
CASES = {
    "name_unresolved": [ev("name_check", "api", host="api.shop.invalid", resolved=False, ip=None)],
    "port_filtered": [ev("port_check", "api", host="localhost", port=18081, resolved=True, result="timeout", ms=2001)],
    "port_mismatch": [ev("port_check", "api", host="localhost", port=18088, resolved=True, result="refused", ms=1)],
    "service_down": [ev("port_check", "api", host="localhost", port=18081, resolved=True, result="refused", ms=1)],
    "gateway_timeout_short": [
        http("edge", 1, "edge", "/report", status=504, ms=806),
        http("api", 2, "direct", "/report", status=200, ms=1212),
    ],
    "cors_blocked": [http("api", 1, "direct", status=200, ms=9, cors={"origin": "http://127.0.0.1:5173", "allow": None, "ok": False})],
    "image_pull": [ev("workload_check", "api", pods=[POD | {"phase": "Pending", "waiting": "ImagePullBackOff"}], endpoints=0, events=[])],
    "oom_killed": [ev("workload_check", "api", pods=[POD | {"last_exit": "OOMKilled", "restarts": 4}], endpoints=0, events=[])],
    "selector_mismatch": [ev("workload_check", "api", pods=[POD | {"ready": True}], endpoints=0, selector={"app": "apii"}, events=[])],
    "pod_not_ready": [
        ev(
            "workload_check",
            "api",
            pods=[POD],
            endpoints=0,
            events=["Unhealthy: Readiness probe failed: HTTP probe failed with statuscode: 404"],
        )
    ],
    "db_auth": [db(connect="auth", sqlstate="28P01")],
    "db_down": [ev("port_check", "db", host="localhost", port=15432, resolved=True, result="refused", ms=1)],
    "db_connections_full": [db(connect="too_many", sqlstate="53300", connections={"used": 34, "idle": 33, "max": 40, "reserved": 7})],
    "db_lock_wait": [db(blocked=[{"pid": 201, "blocker": 188, "seconds": 5}])],
    "db_slow_no_index": [db(slow=[SCAN])],
}


def test_every_cause_has_a_case():
    assert set(CASES) == set(CAUSES)


@pytest.mark.parametrize("cause", CASES)
def test_rule_names_the_cause(cause):
    got = judge(CASES[cause], CAT)
    assert got[0].cause == cause and got[0].confidence == "확실" and got[0].evidence and got[0].note


def test_healthy_service_gives_no_cause():
    fine = [
        ev("name_check", "api", resolved=True, host="localhost", ip="127.0.0.1"),
        ev("port_check", "api", host="localhost", port=18081, resolved=True, result="open", ms=1),
        http("edge", 3, "edge", status=200, ms=12),
        http("api", 4, "direct", status=200, ms=10, cors={"origin": "http://127.0.0.1:5173", "allow": "http://127.0.0.1:5173", "ok": True}),
        db(),
    ]
    assert judge(fine, CAT) == []


def test_probe_that_did_not_run_is_not_evidence():
    assert judge([ev("db_check", "db", ok=False, error="8초 안에 끝나지 않음")], CAT) == []


def test_earlier_layer_comes_first():
    """DNS 조회가 실패하면 데이터베이스가 느린 것은 그다음 문제다"""
    got = [f.cause for f in judge([db(slow=[SCAN]), *CASES["name_unresolved"]], CAT)]
    assert got == ["name_unresolved", "db_slow_no_index"] and ORDER["name_unresolved"] < ORDER["db_slow_no_index"]


def test_fast_full_scan_is_not_a_problem():
    assert judge([db(slow=[SCAN | {"mean_ms": 12.0}])], CAT) == []
    assert judge([db(slow=[SCAN | {"rows_kept": 900_000}])], CAT) == []  # 대부분의 행이 필요한 쿼리는 전체 스캔이 맞다


def test_walking_another_index_is_also_a_full_read():
    """정렬 때문에 기본 키를 역순으로 읽으며 행을 버리는 계획은 Seq Scan으로 표시되지 않는다"""
    f = judge([db(slow=[SCAN | {"node": "Index Scan", "mean_ms": 24.0}])], CAT)[0]
    assert f.cause == "db_slow_no_index" and "최대 1,500,000행" in f.note


def test_short_lock_is_not_a_problem():
    assert judge([db(blocked=[{"pid": 201, "blocker": 188, "seconds": 1}])], CAT) == []


def test_timeout_to_a_wrong_address_is_fixed_by_the_address():
    """같은 증상이라도 상황이 다르면 조치가 다르다"""
    wrong = judge([ev("port_check", "api", host="192.0.2.10", port=18081, resolved=True, result="timeout", ms=2001)], CAT)[0]
    policy = judge(CASES["port_filtered"], CAT)[0]
    assert (wrong.cause, wrong.action) == ("port_filtered", "restore_host") and policy.action is None


def test_stuck_rollout_is_seen_even_while_old_pods_serve():
    """이전 파드가 남아 있어도 멈춘 배포는 찾아낸다. 다만 방금 시작한 파드를 장애로 보지는 않는다"""
    said = ["Unhealthy: Readiness probe failed: HTTP probe failed with statuscode: 404"]
    look = lambda up, events: [
        f.cause
        for f in judge([ev("workload_check", "api", pods=[POD | {"ready": True}, POD | {"up_s": up}], endpoints=1, events=events)], CAT)
    ]
    assert look(40, said) == ["pod_not_ready"] and look(3, said) == [] and look(40, []) == []


def test_gateway_rule_needs_both_sides():
    """게이트웨이가 504여도 백엔드의 정상 응답을 확인하지 못하면 타임아웃 설정을 원인으로 보지 않는다"""
    assert judge([http("edge", 1, "edge", "/report", status=504, ms=806)], CAT) == []
    assert (
        judge([http("edge", 1, "edge", "/report", status=504, ms=806), http("api", 2, "direct", "/orders", status=200, ms=1212)], CAT) == []
    )
