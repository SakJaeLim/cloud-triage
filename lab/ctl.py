"""실습 환경을 로컬 프로세스로 실행한다. 사용법: python -m lab.ctl up | triage | down | wipe | status

데이터베이스는 둘이다. 하나는 점검 대상 서비스용(shop, 15432), 하나는 진단 도우미용(triage, 15433)이다.
점검 대상이 멈춰도 도우미는 동작해야 하므로 분리한다.
비밀번호는 환경을 만들 때마다 새로 생성해 .runtime 안에만 저장한다(.gitignore).

환경을 하나 더 실행하려면 LAB=2를 붙인다. 포트가 100씩 밀리고 파일은 .runtime-2에 따로 저장된다. 테스트를 나눠 병렬로 실행할 때 쓴다.
LAB=k8s는 주문 API만 쿠버네티스에 배포한 환경이다. 생성과 삭제는 lab/kube.py가 한다.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
KUBE = os.environ.get("LAB") == "k8s"
N = 3 if KUBE else int(os.environ.get("LAB", "1"))
SHIFT = 100 * (N - 1)
RT = pathlib.Path(os.environ.get("TRIAGE_RUNTIME", ROOT / (".runtime" if N == 1 else ".runtime-k8s" if KUBE else f".runtime-{N}")))
PG = pathlib.Path(os.environ.get("PG_BIN", "/opt/homebrew/opt/postgresql@18/bin"))
DBS = {"db": ("shop", 15432 + SHIFT, 40), "store": ("triage", 15433 + SHIFT, 40)}
WEB = {"api": ("lab.shop:app", 18081 + SHIFT), "edge": ("lab.edge:app", 18080 + SHIFT), "triage": ("triage.api:app", 18090 + SHIFT)}
EDGE = f"http://127.0.0.1:{WEB['edge'][1]}"
WIRING = {
    "edge": {"timeout_ms": 2000},
    "api": {"host": "localhost", "port": WEB["api"][1], "origins": ["http://127.0.0.1:5173"]},
    "db": {"host": "localhost", "port": DBS["db"][1], "database": "shop", "user": "shop_api"},
}


def sh(*a, **k):
    r = subprocess.run([str(x) for x in a], capture_output=True, text=True, **k)
    if r.returncode:
        raise RuntimeError(f"{pathlib.Path(str(a[0])).name}: {r.stderr.strip()[-400:]}")
    return r.stdout


def listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def wait_for(port: int, want: bool = True, s: float = 15) -> None:
    end = time.time() + s
    while listening(port) != want:
        if time.time() > end:
            raise RuntimeError(f"{port}번 포트가 {'열리지' if want else '닫히지'} 않음")
        time.sleep(0.1)


def init() -> None:
    if (RT / "env.json").exists():
        return
    (RT / "secrets").mkdir(parents=True, exist_ok=True)
    os.chmod(RT, 0o700)
    pw = {k: secrets.token_urlsafe(18) for k in ("owner", "app", "stats", "probe", "runner", "shop_api")}
    for name, (dbname, port, conns) in DBS.items():
        d, f = RT / f"pg-{name}", RT / "secrets/owner.pw"
        f.write_text(pw["owner"])
        sh(PG / "initdb", "-D", d, "-U", "owner", f"--pwfile={f}", "-A", "scram-sha-256", "-E", "UTF8", "--locale=C")
        with (d / "postgresql.conf").open("a") as c:
            c.write(
                f"\nport={port}\nlisten_addresses='127.0.0.1,::1'\nunix_socket_directories=''\nmax_connections={conns}\nreserved_connections=4\nshared_buffers=96MB\nmax_wal_size=512MB\n"
                f"shared_preload_libraries='pg_stat_statements'\nmax_parallel_workers_per_gather=0\nlog_min_messages=fatal\nfsync=off\n"
            )
        start(name)
        psql(name, "postgres", pw["owner"], "-c", f"create database {dbname}")
    f.unlink()
    for q in ("db/01_schema.sql", "db/02_roles.sql"):
        psql("store", "triage", pw["owner"], "-f", ROOT / q)
    for q in ("db/03_target_roles.sql", "lab/schema.sql"):
        psql("db", "shop", pw["owner"], "-f", ROOT / q)
    for name, db, role, k in (
        ("store", "triage", "triage_app", "app"),
        ("store", "triage", "triage_stats", "stats"),
        ("db", "shop", "triage_probe", "probe"),
        ("db", "shop", "triage_runner", "runner"),
        ("db", "shop", "shop_api", "shop_api"),
    ):
        psql(name, db, pw["owner"], sql=f"alter role {role} password '{pw[k]}';")  # 명령줄 인자로 넘기면 프로세스 목록에 노출된다
    (RT / "secrets/db.txt").write_text(pw["shop_api"])
    (RT / "secrets/db.prev").write_text(pw["shop_api"])
    (RT / "wiring.json").write_text(json.dumps(WIRING, indent=1))
    token = secrets.token_urlsafe(18)
    (RT / "secrets/approver.txt").write_text(token)  # 승인자가 화면에 입력하는 토큰. 서버에는 해시만 전달한다
    dsn = lambda u, p, port, db: f"postgresql://{u}:{p}@127.0.0.1:{port}/{db}"
    e = {
        "TRIAGE_DSN_APP": dsn("triage_app", pw["app"], DBS["store"][1], "triage"),
        "TRIAGE_DSN_STATS": dsn("triage_stats", pw["stats"], DBS["store"][1], "triage"),
        "TRIAGE_DSN_PROBE": dsn("triage_probe", pw["probe"], DBS["db"][1], "shop"),
        "TRIAGE_DSN_RUNNER": dsn("triage_runner", pw["runner"], DBS["db"][1], "shop"),
        "TRIAGE_APPROVERS": f"oncall:{hashlib.sha256(token.encode()).hexdigest()}",
        "LAB_DSN_SHOP_OWNER": dsn("owner", pw["owner"], DBS["db"][1], "shop"),
        "LAB_DSN_STORE_OWNER": dsn("owner", pw["owner"], DBS["store"][1], "triage"),
    }  # 도우미는 LAB_으로 시작하는 값을 쓰지 않는다
    if SHIFT:  # 카탈로그의 포트도 이 환경에 맞춰 바꾼다
        c = yaml.safe_load((ROOT / "catalog.yaml").read_text(encoding="utf-8"))
        for s in c["services"].values():
            s["port"] += SHIFT
        if KUBE:
            for name, more in yaml.safe_load((ROOT / "catalog.k8s.yaml").read_text(encoding="utf-8")).items():
                c["services"][name] |= more
        (RT / "catalog.yaml").write_text(yaml.safe_dump(c, allow_unicode=True, sort_keys=False), encoding="utf-8")
        e["TRIAGE_CATALOG"] = str(RT / "catalog.yaml")
    (RT / "env.json").write_text(json.dumps(e, indent=1))
    for p in [RT / "env.json", *(RT / "secrets").iterdir()]:
        os.chmod(p, 0o600)


def psql(name: str, db: str, pw: str, *a, sql: str | None = None) -> str:
    return sh(
        PG / "psql",
        "-X",
        "-q",
        "-v",
        "ON_ERROR_STOP=1",
        "-h",
        "127.0.0.1",
        "-p",
        DBS[name][1],
        "-U",
        "owner",
        "-d",
        db,
        *a,
        *(["-f", "-"] if sql else []),
        env={**os.environ, "PGPASSWORD": pw},
        input=sql,
    )


def load_cards() -> None:
    sh(sys.executable, ROOT / "db/load_cards.py", env=environ())


def environ() -> dict[str, str]:
    return {**os.environ, **json.loads((RT / "env.json").read_text()), "TRIAGE_RUNTIME": str(RT), "PYTHONPATH": str(ROOT)}


def start(name: str) -> None:
    if name in DBS:
        if not listening(DBS[name][1]):
            sh(PG / "pg_ctl", "-D", RT / f"pg-{name}", "-l", RT / f"pg-{name}.log", "-w", "start")
        return
    app, port = WEB[name]
    if KUBE and name == "api":
        return scale(2)
    if listening(port):
        return
    log = (RT / f"{name}.log").open("a")
    p = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT,
        env=environ(),
        stdout=log,
        stderr=log,
        start_new_session=True,
    )
    (RT / f"{name}.pid").write_text(str(p.pid))
    wait_for(port)


def scale(n: int) -> None:
    sh("kubectl", "--kubeconfig", RT / "kube-admin.yaml", "scale", "deployment/api", "-n", "shop", f"--replicas={n}")


def stop(name: str) -> None:
    if name in DBS:
        if listening(DBS[name][1]):
            sh(PG / "pg_ctl", "-D", RT / f"pg-{name}", "-m", "fast", "-w", "stop")
        return
    if KUBE and name == "api":
        return scale(0)
    f = RT / f"{name}.pid"
    if f.exists():
        try:
            os.kill(int(f.read_text()), signal.SIGTERM)
        except ProcessLookupError:
            pass
        f.unlink()
        wait_for(WEB[name][1], False)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "status"
    if what == "init":
        init()
    elif what == "up":
        init()
        [start(n) for n in ("store", "db", "api", "edge")]
        load_cards()
    elif what == "down":
        [stop(n) for n in ("triage", "edge", "api", "db", "store")]
    elif what == "triage":  # 코드를 바꾼 뒤 재시작할 때도 쓴다
        stop("triage")
        start("triage")
    elif what == "wipe":
        [stop(n) for n in ("triage", "edge", "api", "db", "store") if not (KUBE and n == "api")]  # 파드는 클러스터와 함께 삭제된다
        shutil.rmtree(RT)
        sys.exit()
    print({n: listening(p) for n, p in [*((n, v[1]) for n, v in DBS.items()), *((n, v[1]) for n, v in WEB.items())]})
