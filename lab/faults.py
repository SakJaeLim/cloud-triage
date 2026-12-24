"""장애 11가지를 주입하고 해제한다. 사용법: python -m lab.faults list | inject 이름 | clear

원인 이름은 triage/causes.py와 같다. 증상 글은 장애를 겪는 사람이 쓸 만한 문장으로 세 가지씩 적었고, 원인을 미리 말하지 않는다.
쿠버네티스가 필요한 네 가지(image_pull, oom_killed, selector_mismatch, pod_not_ready)는 lab/kube_faults.py에 있다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx
import psycopg

from . import ctl

RT = ctl.RT
held: list[subprocess.Popen] = []


def wire(name: str, **v) -> None:
    f = RT / "wiring.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    d[name] |= v
    f.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def hold(what: str) -> str:
    p = subprocess.Popen(
        [sys.executable, "-m", "lab.hold", what],
        cwd=ctl.ROOT,
        env=ctl.environ(),
        stdout=subprocess.PIPE,
        stderr=(RT / "hold.log").open("a"),  # 물려받은 출력을 쥐고 있으면 이 명령을 부른 쪽이 끝나지 않는다
        text=True,
        start_new_session=True,
    )
    held.append(p)
    (RT / "held.pid").open("a").write(f"{p.pid}\n")
    return p.stdout.readline().strip()


def owner(sql: str) -> None:
    with psycopg.connect(json.loads((RT / "env.json").read_text())["LAB_DSN_SHOP_OWNER"], autocommit=True) as c:
        c.execute(sql)


def poke(path: str, n: int = 1, method: str = "GET") -> None:
    for _ in range(n):
        try:
            httpx.request(method, ctl.EDGE + path, timeout=8)
        except httpx.HTTPError:
            pass


def wrong_secret() -> None:
    f = RT / "secrets/db.txt"
    (RT / "secrets/db.prev").write_text(f.read_text())
    f.write_text("rotated-but-not-applied")
    ctl.stop("api")  # 새로 접속해야 증상이 나타난다
    ctl.start("api")


def password_changed_in_db() -> None:
    """데이터베이스에서만 비밀번호가 바뀐 상황. 직전 버전으로 되돌리는 조치가 통하지 않으므로 자동 롤백을 확인하는 데 쓴다"""
    now = RT / "secrets/db.txt"
    (RT / "secrets/db.keep").write_text(now.read_text())  # clear()가 이 값으로 되돌린다
    (RT / "secrets/db.prev").write_text("retired-long-ago")
    owner("alter role shop_api password 'changed-only-in-database'")
    ctl.stop("api")
    ctl.start("api")


def connections_full() -> None:
    ctl.stop("api")  # 이미 맺어 둔 연결로는 계속 응답하므로, 새로 접속해야 증상이 나타난다
    hold("connections")
    ctl.start("api")


def lock_wait() -> None:
    hold("lock")
    threading.Thread(target=poke, args=("/orders/1/ship", 1, "POST"), daemon=True).start()
    time.sleep(3.5)  # 대기 시간이 3초를 넘게 한다


def no_index() -> None:
    owner("drop index if exists public.ix_orders_customer_id")
    owner("select pg_stat_statements_reset()")
    poke("/orders?customer=77", 4)


@dataclass(frozen=True)
class Fault:
    cause: str
    inject: Callable[[], object]
    symptoms: tuple[str, str, str]


FAULTS = {
    f.cause: f
    for f in [
        Fault(
            "name_unresolved",
            lambda: wire("api", host="api.shop.invalid"),
            (
                "주문 화면이 502 Bad Gateway만 떠요. 어제 저녁까지는 됐어요.",
                "배포 설정을 정리한 뒤로 사이트 전체가 안 열립니다",
                "게이트웨이 로그에 getaddrinfo ENOTFOUND가 계속 찍혀요",
            ),
        ),
        Fault(
            "port_filtered",
            lambda: wire("api", host="192.0.2.10"),
            (
                "주문 목록을 누르면 한참 돌다가 504가 나요",
                "게이트웨이에서 주문 API로 가는 연결이 전부 ETIMEDOUT입니다",
                "화면이 몇 초 멈췄다가 오류가 떠요. 서버는 살아 있다고 합니다",
            ),
        ),
        Fault(
            "port_mismatch",
            lambda: wire("api", port=18088 + ctl.SHIFT),
            (
                "컨테이너 설정을 바꾸고 나서 주문 API가 connection refused예요",
                "게이트웨이에서 502가 납니다. API 프로세스는 떠 있어요",
                "프록시 설정 파일을 새로 올린 뒤로 주문이 안 됩니다",
            ),
        ),
        Fault(
            "service_down",
            lambda: ctl.stop("api"),
            ("주문 API 호출이 ECONNREFUSED로 실패해요", "사이트가 갑자기 502예요. 아무것도 안 바꿨습니다", "주문도 매출도 다 안 열려요"),
        ),
        Fault(
            "gateway_timeout_short",
            lambda: wire("edge", timeout_ms=800),
            (
                "월 매출 보고서만 504 Gateway Timeout이 나요. 다른 화면은 괜찮아요",
                "/report 를 누르면 1초도 안 돼서 끊겨요",
                "보고서를 뽑으면 실패하는데 API 로그에는 200으로 남아 있어요",
            ),
        ),
        Fault(
            "cors_blocked",
            lambda: wire("api", origins=[]),
            (
                "브라우저 콘솔에 blocked by CORS policy가 떠요. curl로는 잘 됩니다",
                "프런트 주소를 옮긴 뒤로 주문 목록이 비어 보여요. 포스트맨으로는 나와요",
                "화면에서만 Failed to fetch가 나고 주문 API 로그에는 요청이 200이에요",
            ),
        ),
        Fault(
            "db_auth",
            wrong_secret,
            (
                "비밀번호를 교체한 뒤로 주문이 503이에요",
                "API 로그에 password authentication failed for user가 찍혀요",
                "주문 API를 재시작했더니 데이터베이스에 연결하지 못했다고 나와요",
            ),
        ),
        Fault(
            "db_down",
            lambda: ctl.stop("db"),
            (
                "주문 화면에 '데이터베이스에 연결하지 못했습니다'가 떠요",
                "모든 주문 조회가 503입니다. API 자체는 떠 있어요",
                "디비 쪽 connection refused가 계속 나요",
            ),
        ),
        Fault(
            "db_connections_full",
            connections_full,
            (
                "배치를 돌린 뒤부터 주문이 503이에요. 데이터베이스는 켜져 있어요",
                "로그에 remaining connection slots are reserved가 나와요",
                "접속이 됐다 안 됐다 하더니 이제는 계속 503이에요",
            ),
        ),
        Fault(
            "db_lock_wait",
            lock_wait,
            (
                "주문 하나만 배송 처리가 안 끝나요. 다른 주문은 바로 됩니다",
                "배송 버튼을 누르면 계속 돌기만 해요. 조회는 잘 돼요",
                "데이터베이스에서 update가 안 끝나고 멈춰 있어요",
            ),
        ),
        Fault(
            "db_slow_no_index",
            no_index,
            (
                "주문 목록이 예전보다 훨씬 느려졌어요. 오류는 없어요",
                "고객별 주문 조회가 데이터가 쌓이면서 점점 느려져요",
                "디비 CPU가 계속 높고 주문 조회가 오래 걸려요",
            ),
        ),
    ]
}


DRILLS = {"password_changed_in_db": password_changed_in_db}  # 원인 목록에는 넣지 않고 롤백 시연과 테스트에만 쓴다


def clear() -> None:
    """어떤 장애가 주입돼 있든 초기 상태로 되돌린다"""
    f = RT / "held.pid"
    if f.exists():
        for pid in f.read_text().split():
            try:
                os.kill(int(pid), 15)
            except ProcessLookupError:
                pass
        f.unlink()
    held.clear()
    (RT / "wiring.json").write_text(json.dumps(ctl.WIRING, indent=1), encoding="utf-8")
    p = RT / "secrets/db.prev"
    if (RT / "secrets/db.txt").read_text() == "rotated-but-not-applied":
        (RT / "secrets/db.txt").write_text(p.read_text())
        ctl.stop("api")
    ctl.start("db")
    keep = RT / "secrets/db.keep"
    if keep.exists():
        owner(f"alter role shop_api password '{keep.read_text()}'")
        [(RT / f"secrets/db.{x}").write_text(keep.read_text()) for x in ("txt", "prev")]
        keep.unlink()
        ctl.stop("api")
    owner("create index if not exists ix_orders_customer_id on public.orders (customer_id)")
    owner("select pg_stat_statements_reset()")
    [ctl.start(n) for n in ("api", "edge")]


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "list"
    if what == "inject":
        (DRILLS[sys.argv[2]] if sys.argv[2] in DRILLS else FAULTS[sys.argv[2]].inject)()
        print(f"{sys.argv[2]} 장애를 주입했습니다")
    elif what == "clear":
        clear()
    else:
        for f in FAULTS.values():
            print(f"{f.cause:24}{f.symptoms[0]}")
