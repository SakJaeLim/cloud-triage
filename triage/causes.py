"""증거에서 원인을 정하는 규칙.

모델은 여기에 끼어들지 않는다. 같은 증거에는 늘 같은 원인이 나와야 다음 날 사람이 되짚을 수 있기 때문이다.
규칙은 요청이 지나는 순서(DNS, 네트워크, 게이트웨이, 워크로드, 앱, 인증, 데이터베이스)로 적었다.
앞에서 막혔으면 뒤의 증상은 그 결과일 뿐이므로, 앞 단계의 원인이 먼저 온다.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .models import Evidence, Finding

LAYERS = ["DNS", "네트워크", "게이트웨이", "워크로드", "앱", "인증", "데이터베이스"]


@dataclass(frozen=True)
class Cause:
    id: str
    layer: str
    title: str
    action: str | None  # triage/actions.py 의 조치 이름. None 이면 사람이 직접 처리한다


CAUSES = {
    c.id: c
    for c in [
        Cause("name_unresolved", "DNS", "호스트 이름이 조회되지 않습니다", "restore_host"),
        Cause("port_filtered", "네트워크", "네트워크 경로에서 패킷이 차단됩니다", None),  # 네트워크 규칙은 영향 범위가 넓어 사람이 처리한다
        Cause("port_mismatch", "네트워크", "호출하는 포트가 잘못 설정돼 있습니다", "restore_port"),
        Cause("service_down", "네트워크", "해당 포트에서 실행 중인 서비스가 없습니다", "start_service"),
        Cause("gateway_timeout_short", "게이트웨이", "게이트웨이 타임아웃이 백엔드 처리 시간보다 짧습니다", "raise_gateway_timeout"),
        Cause("cors_blocked", "게이트웨이", "서버가 프런트엔드 출처(Origin)를 허용하지 않습니다", "allow_origin"),
        Cause("image_pull", "워크로드", "컨테이너 이미지를 내려받지 못합니다", "rollout_undo"),
        Cause("oom_killed", "워크로드", "메모리 제한을 초과해 컨테이너가 종료됐습니다", "raise_memory_limit"),
        Cause("selector_mismatch", "워크로드", "Service의 selector가 파드 레이블과 맞지 않습니다", "restore_selector"),
        Cause("pod_not_ready", "워크로드", "파드가 readiness 프로브를 통과하지 못합니다", "rollout_undo"),
        Cause("db_auth", "인증", "데이터베이스 비밀번호 인증에 실패합니다", "restore_db_secret"),
        Cause("db_down", "데이터베이스", "데이터베이스가 실행 중이 아닙니다", "start_service"),
        Cause("db_connections_full", "데이터베이스", "데이터베이스 연결 수가 한도에 도달했습니다", "end_idle_sessions"),
        Cause("db_lock_wait", "데이터베이스", "다른 세션의 잠금 때문에 쿼리가 대기합니다", "end_blocking_session"),
        Cause("db_slow_no_index", "데이터베이스", "인덱스가 없어 테이블 전체를 스캔합니다", "create_index"),
    ]
}
ORDER = {c: i for i, c in enumerate(CAUSES)}

NEED_STATUS = {"db_connections_full", "db_lock_wait", "db_slow_no_index"}  # 점검 계정으로 상태를 조회해야 판단할 수 있는 원인

WARMUP_S = 10  # 시작한 지 이보다 짧은 파드는 Ready가 아니어도 문제로 보지 않는다
SLOW_MS = 20  # 이보다 빠른 쿼리는 전체 스캔이어도 문제로 보지 않는다. 실습 테이블 150만 행은 인덱스가 있으면 0.1ms, 없으면 36ms였다

Rule = Callable[[list[Evidence], dict], Iterator[Finding]]
RULES: list[Rule] = []


def rule(f: Rule) -> Rule:
    RULES.append(f)
    return f


def label(kv: dict | None) -> str:
    return ", ".join(f"{k}={v or '(없음)'}" for k, v in (kv or {}).items()) or "없음"


def selector_vs_label(r: dict) -> str:
    """Service가 찾는 값과 파드가 가진 값을 함께 적는다. 한쪽만 적으면 모델이 둘을 바꿔 설명한다"""
    return f"Service의 selector는 {label(r.get('selector'))}이고 파드의 레이블은 {label(r.get('labels'))}입니다"


def pick(ev: list[Evidence], probe: str) -> Iterator[Evidence]:
    return (e for e in ev if e.probe == probe and e.ok)


@rule
def names(ev, cat):
    for e in pick(ev, "name_check"):
        if e.result.get("resolved") is False:
            yield Finding(
                cause="name_unresolved",
                confidence="확실",
                evidence=[e.id],
                note=f"{e.result['host']} 이름을 조회했지만 IP를 찾지 못했습니다.",
                params={"service": e.target},
            )


@rule
def ports(ev, cat):
    for e in pick(ev, "port_check"):
        r, svc = e.result, cat["services"][e.target]
        if r["result"] == "timeout":
            moved = r["host"] != svc["host"]  # 경로가 막힌 것인지, 잘못된 주소를 호출하는 것인지
            yield Finding(
                cause="port_filtered",
                confidence="확실" if r.get("resolved") else "유력",
                evidence=[e.id],
                note=f"{r['host']}:{r['port']} 연결에 {r['ms']}ms 동안 응답이 없었습니다. 프로세스만 꺼져 있다면 바로 거절됩니다."
                + (f" 카탈로그에 등록된 주소는 {svc['host']}입니다." if moved else ""),
                params={"service": e.target},
                action="restore_host" if moved else None,
            )
        if r["result"] == "refused":
            if r["port"] != svc["port"]:
                yield Finding(
                    cause="port_mismatch",
                    confidence="확실",
                    evidence=[e.id],
                    note=f"{r['port']}번 포트로 호출하는데 카탈로그에는 {svc['port']}번으로 등록돼 있습니다.",
                    params={"service": e.target},
                )
            else:
                yield Finding(
                    cause="db_down" if svc.get("kind") == "postgres" else "service_down",
                    confidence="확실",
                    evidence=[e.id],
                    note=f"{r['host']}:{r['port']} 연결이 바로 거절됐습니다. 네트워크 경로는 열려 있고 수신하는 프로세스가 없습니다.",
                    params={"service": e.target},
                )


@rule
def gateway(ev, cat):
    via = [e for e in pick(ev, "http_check") if e.result.get("via") == "edge" and e.result.get("status") == 504]
    direct = [e for e in pick(ev, "http_check") if e.result.get("via") == "direct" and e.result.get("status") == 200]
    for g in via:
        for d in direct:
            if g.result.get("path") == d.result.get("path") and d.result["ms"] >= g.result["ms"] - 50:
                yield Finding(
                    cause="gateway_timeout_short",
                    confidence="확실",
                    evidence=[g.id, d.id],
                    note=f"게이트웨이는 {g.result['ms']}ms에 연결을 끊었는데 백엔드는 {d.result['ms']}ms에 정상 응답했습니다.",
                    params={"service": g.target, "need_ms": d.result["ms"]},
                )


@rule
def cors(ev, cat):
    for e in pick(ev, "http_check"):
        c = e.result.get("cors")
        if c and not c["ok"] and e.result.get("via") == "direct":  # 게이트웨이는 헤더를 전달만 한다. 고칠 곳은 백엔드다
            yield Finding(
                cause="cors_blocked",
                confidence="확실",
                evidence=[e.id],
                note=f"사전 요청(OPTIONS) 응답에 {c['origin']} 출처를 허용하는 헤더가 없습니다.",
                params={"service": e.target, "origin": c["origin"]},
            )


@rule
def workloads(ev, cat):
    for e in pick(ev, "workload_check"):
        r = e.result
        pods = r.get("pods", [])
        for p in pods:
            if p.get("waiting") in ("ImagePullBackOff", "ErrImagePull", "InvalidImageName"):
                yield Finding(
                    cause="image_pull",
                    confidence="확실",
                    evidence=[e.id],
                    note=f"{p['name']} 파드가 {p['image']} 이미지를 받지 못해 {p['waiting']} 상태입니다.",
                    params={"service": e.target},
                )
                break
        for p in pods:
            if p.get("last_exit") == "OOMKilled":
                yield Finding(
                    cause="oom_killed",
                    confidence="확실",
                    evidence=[e.id],
                    note=f"{p['name']} 파드의 직전 종료 사유가 OOMKilled이고 메모리 제한은 {p.get('mem_limit', '없음')}입니다.",
                    params={"service": e.target, "limit": p.get("mem_limit")},
                )
                break
        ready = [p for p in pods if p.get("ready")]
        if ready and r.get("endpoints") == 0:
            yield Finding(
                cause="selector_mismatch",
                confidence="확실",
                evidence=[e.id],
                note=f"Ready 파드가 {len(ready)}개인데 Service에 연결된 엔드포인트는 0개입니다. {selector_vs_label(r)}.",
                params={"service": e.target},
            )
        idle = [  # 방금 시작한 파드는 아직 준비 중일 뿐이다
            p
            for p in pods
            if p.get("phase") == "Running"
            and not p.get("ready")
            and not p.get("waiting")
            and p.get("last_exit") != "OOMKilled"
            and (p.get("up_s") or 0) >= WARMUP_S
        ]
        sure = any("Readiness probe failed" in x for x in r.get("events", []))
        if idle and (sure or not ready):  # 이전 파드가 남아 있어도 새 파드가 Ready가 되지 못하면 배포는 멈춘 것이다
            yield Finding(
                cause="pod_not_ready",
                confidence="확실" if sure else "유력",
                evidence=[e.id],
                note=f"파드 {len(idle)}개가 Running이지만 Ready 상태가 아닙니다."
                + (" readiness 프로브 실패 이벤트가 있습니다." if sure else ""),
                params={"service": e.target},
            )


@rule
def database(ev, cat):
    for e in pick(ev, "db_check"):
        r = e.result
        if r["connect"] == "auth":
            yield Finding(
                cause="db_auth",
                confidence="확실",
                evidence=[e.id],
                note=f"서비스 계정으로 접속했더니 {r['sqlstate']}(비밀번호 인증 실패)로 거절됐습니다.",
                params={"service": e.target},
            )
        n = r.get("connections")
        if r["connect"] == "too_many" or (n and n["used"] >= n["max"] - n["reserved"]):
            yield Finding(
                cause="db_connections_full",
                confidence="확실" if r["connect"] == "too_many" else "유력",
                evidence=[e.id],
                note=f"일반 계정이 쓸 수 있는 연결 {n['max'] - n['reserved']}개가 모두 사용 중이고, 그중 {n['idle']}개는 유휴 상태입니다."
                if n
                else "데이터베이스가 53300(연결 수 초과)으로 거절했습니다.",
                params={"service": e.target},
            )
        for b in r.get("blocked", []):
            if b["seconds"] >= 3:
                yield Finding(
                    cause="db_lock_wait",
                    confidence="확실",
                    evidence=[e.id],
                    note=f"{b['pid']}번 세션이 {b['blocker']}번 세션의 잠금을 {b['seconds']}초째 기다립니다.",
                    params={"service": e.target, "pid": b["blocker"]},
                )
                break
        for s in r.get("slow", []):
            if s.get("seq_scan") and s["rows_read"] >= 50 * max(1, s["rows_kept"]) and s["mean_ms"] >= SLOW_MS:
                yield Finding(
                    cause="db_slow_no_index",
                    confidence="확실",
                    evidence=[e.id],
                    note=f"{s['table']} 테이블에서 {'' if s.get('node', 'Seq Scan') == 'Seq Scan' else '최대 '}{s['rows_read']:,}행을 읽어 "
                    f"{s['rows_kept']:,}행만 씁니다. 평균 {s['mean_ms']:.0f}ms입니다.",
                    params={"service": e.target, "table": s["table"], "columns": s["filter_columns"]},
                )
                break


def judge(ev: list[Evidence], cat: dict) -> list[Finding]:
    """확실한 것을 앞에, 확신도가 같으면 요청이 먼저 지나는 계층을 앞에 둔다. 같은 원인은 한 번만 낸다"""
    got: dict[str, Finding] = {}
    for r in RULES:
        for f in r(ev, cat):
            if f.cause not in got or (got[f.cause].confidence, f.confidence) == ("유력", "확실"):
                got[f.cause] = f
    return sorted(got.values(), key=lambda f: (f.confidence != "확실", ORDER[f.cause]))
