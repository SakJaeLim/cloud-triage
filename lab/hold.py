"""장애 상태를 유지하는 보조 프로세스. 호출한 쪽이 종료하면 장애도 사라진다. 사용법: python -m lab.hold connections | lock"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import time

import psycopg

RT = pathlib.Path(os.environ["TRIAGE_RUNTIME"])


def shop() -> psycopg.Connection:
    w = json.loads((RT / "wiring.json").read_text(encoding="utf-8"))["db"]
    return psycopg.connect(
        host="127.0.0.1",
        port=w["port"],
        dbname=w["database"],
        user=w["user"],
        password=(RT / "secrets/db.txt").read_text().strip(),
        application_name="batch",
    )


def connections() -> None:
    """반납하지 않는 연결을 한도까지 쌓는다"""
    held = []
    try:
        while len(held) < 200:
            held.append(shop())
    except psycopg.OperationalError:
        pass
    print("ready", len(held), flush=True)
    time.sleep(600)


def lock() -> None:
    """주문 한 행을 변경하고 커밋도 롤백도 하지 않은 채 멈춘다"""
    c = shop()
    c.execute("update public.orders set note = 'batch' where id = 1")
    print("ready", c.info.backend_pid, flush=True)
    time.sleep(600)


if __name__ == "__main__":
    {"connections": connections, "lock": lock}[sys.argv[1]]()
