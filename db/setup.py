"""도우미의 저장소를 준비한다: 스키마, 역할, 비밀번호, 사례 카드. 여러 번 실행해도 결과가 같다.

사용법: python db/setup.py      compose의 setup 서비스와 Azure의 job-triage-setup이 실행한다
관리자 연결 문자열(STORE_DSN_ADMIN)은 이 작업에만 전달하고, 계속 실행되는 앱에는 전달하지 않는다.
역할의 비밀번호는 앱이 쓰는 연결 문자열에서 읽는다. 두 곳에 따로 적으면 언젠가 어긋난다.
"""

from __future__ import annotations

import os
import pathlib

import load_cards
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

HERE = pathlib.Path(__file__).resolve().parent


def main() -> None:
    with psycopg.connect(os.environ["STORE_DSN_ADMIN"], autocommit=True) as c:
        for f in ("01_schema.sql", "02_roles.sql"):
            c.execute((HERE / f).read_text(encoding="utf-8"))
        for role, key in (("triage_app", "TRIAGE_DSN_APP"), ("triage_stats", "TRIAGE_DSN_STATS")):
            password = conninfo_to_dict(os.environ[key])["password"]
            # 해시로 바꿔서 보낸다. 원문을 보내면 서버의 쿼리 로그에 남을 수 있다
            hashed = c.pgconn.encrypt_password(password.encode(), role.encode(), b"scram-sha-256").decode()
            c.execute(sql.SQL("alter role {} password {}").format(sql.Identifier(role), sql.Literal(hashed)))
        print("스키마와 역할 준비 완료")
    load_cards.main()


if __name__ == "__main__":
    main()
