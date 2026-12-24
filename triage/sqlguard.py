"""통계 질문이 만든 SQL을 실행 전에 검증한다.

방어는 두 단계다. 데이터베이스에서는 stats 뷰만 볼 수 있는 읽기 전용 역할로 실행한다(db/02_roles.sql).
여기서는 구문을 분석해 SELECT 한 문장만 통과시킨다. 한쪽이 뚫려도 다른 쪽이 막도록 서로 독립적으로 둔다.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp

VIEWS = {"incidents", "probe_runs", "actions"}
MAX_ROWS = 200
DENY_FUNC = {
    "pg_sleep",
    "pg_read_file",
    "pg_ls_dir",
    "pg_read_binary_file",
    "lo_import",
    "lo_export",
    "dblink",
    "dblink_exec",
    "set_config",
    "current_setting",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "query_to_xml",
    "database_to_xml",
}


class Blocked(ValueError):
    pass


class Unreadable(Blocked):
    """위험해서가 아니라 문법이 틀려서 분석하지 못한 것. 한 번 다시 쓰게 해도 된다"""


def guard(sql: str) -> str:
    """안전한 SELECT 한 문장으로 바꿔 반환한다. 아니면 이유를 담아 차단한다"""
    try:
        parts = [p for p in sqlglot.parse(sql, read="postgres") if p is not None]
    except sqlglot.errors.SqlglotError as e:
        raise Unreadable("SQL 문법이 틀렸습니다") from e
    if len(parts) != 1:
        raise Blocked("SQL은 한 문장만 실행할 수 있습니다")
    q = parts[0]
    if not isinstance(q, (exp.Select, exp.SetOperation)):
        raise Blocked("SELECT만 실행할 수 있습니다")
    for n in q.walk():
        if isinstance(n, (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command, exp.Into, exp.Lock)):
            raise Blocked("읽기만 할 수 있습니다")
        if isinstance(n, exp.Func):
            name = (n.name if isinstance(n, exp.Anonymous) else n.sql_name()).lower()
            if name in DENY_FUNC or name.startswith("pg_"):
                raise Blocked(f"쓸 수 없는 함수입니다: {name}")
    ctes = {c.alias_or_name.lower() for c in q.find_all(exp.CTE)}
    for t in q.find_all(exp.Table):
        if t.db and t.db.lower() != "stats":
            raise Blocked(f"조회할 수 없는 스키마입니다: {t.db}")
        if t.name.lower() not in VIEWS | ctes:
            raise Blocked(f"조회할 수 없는 테이블입니다: {t.name}")
    return exp.select("*").from_(q.subquery("q")).limit(MAX_ROWS).sql(dialect="postgres")
