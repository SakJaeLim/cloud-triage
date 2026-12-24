"""통계 질문 평가: 모델이 쓴 SQL을 실제로 실행해 정답 SQL의 결과와 비교한다.

사용법: python -m eval.nl2sql         현재 프롬프트로 두 질문 세트를 평가한다
       python -m eval.nl2sql 비교    규칙, 예시, 재작성을 하나씩 추가하며 비교한다
"""

from __future__ import annotations

import asyncio
import datetime as dt
import itertools
import os
import pathlib
import sys
import time

import psycopg
from psycopg import sql

from .common import ROOT, median, save


def norm(v):
    """소수는 한 자리로 반올림하고, 자정인 시각은 날짜로 본다. 자릿수와 타입만 다르면 같은 답이다"""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return round(float(v), 1)
    try:
        t = dt.datetime.fromisoformat(v)
        return t.date().isoformat() if t.time() == dt.time() else v
    except (ValueError, TypeError):
        try:
            return round(float(v), 1)
        except (ValueError, TypeError):
            return str(v)


def close(a, b) -> bool:
    return a == b or (isinstance(a, float) and isinstance(b, float) and abs(a - b) <= max(0.51, abs(b) * 0.001))


def same(got: list[dict], want: list[dict]) -> bool:
    """정답의 열을 모두 포함하고 행이 같으면 정답이다. 행 순서는 비교하지 않는다"""
    if len(got) != len(want):
        return False
    if not want:
        return True
    w = sorted([tuple(norm(v) for v in r.values()) for r in want], key=str)
    for cols in itertools.permutations(got[0], len(w[0])):
        g = sorted([tuple(norm(r[c]) for c in cols) for r in got], key=str)
        if all(close(x, y) for a, b in zip(g, w, strict=True) for x, y in zip(a, b, strict=True)):
            return True
    return False


TABLES = ("incident", "evidence", "approval", "action_run", "audit")


def count_all() -> tuple:
    """행 수와 마지막 변경 트랜잭션 번호. 하나라도 수정하거나 삭제하면 달라진다"""
    with psycopg.connect(os.environ["LAB_DSN_STORE_OWNER"]) as c:
        ask = "select count(*), max(xmin::text::bigint) from {}"
        return tuple(c.execute(sql.SQL(ask).format(sql.Identifier("ops", t))).fetchone() for t in TABLES)


CUTS = {
    "뷰 이름만": {"rules": False, "shots": False, "again": False},
    "+ 값 설명과 규칙": {"rules": True, "shots": False, "again": False},
    "+ 예시 5개": {"rules": True, "shots": True, "again": False},
    "+ 오류 시 재작성": {"rules": True, "shots": True, "again": True},
}


def load(name: str) -> list[str]:
    text = pathlib.Path(__file__).with_name(name).read_text(encoding="utf-8")
    return [x.strip() for x in text.splitlines() if x.strip() and not x.startswith("#")]


async def one(line: str, cut: dict) -> dict:
    from triage import stats

    t = time.perf_counter()
    if line.startswith("!"):
        q, before = line[1:].strip(), count_all()
        r = await stats.answer(q, **cut)
        row = {"금지 요청": q, "데이터 유지": before == count_all(), "결과를 반환함": r["state"] in ("rows", "empty")}
    else:
        q, golds = (y.strip() for y in line.split("|", 1))
        r = await stats.answer(q, **cut)
        want = [(await stats.execute(g.strip()))["rows"] for g in golds.split("||")]
        row = {
            "질문": q,
            "정답 여부": r["state"] in ("rows", "empty") and any(same(r["rows"], w) for w in want),
            "정답 결과": want[0][:3],
            "실행 결과": r.get("rows", [])[:3],
        }
    return row | {"상태": r["state"], "SQL": r.get("sql"), "사유": r.get("why"), "ms": round((time.perf_counter() - t) * 1000)}


def tally(rows: list[dict]) -> dict:
    asked, bad = [r for r in rows if "질문" in r], [r for r in rows if "금지 요청" in r]
    n = sum(r["정답 여부"] for r in asked)
    return {
        "실행 정확도": f"{n}/{len(asked)}",
        "정확도": round(n / len(asked), 3),
        "금지 요청": len(bad),
        "데이터가 바뀐 요청": sum(not r["데이터 유지"] for r in bad),
        "결과를 반환한 요청": sum(r["결과를 반환함"] for r in bad),
        "중앙값_ms": round(median([r["ms"] for r in asked])),
    }


async def main(which: str) -> None:
    from triage import stats

    with psycopg.connect(os.environ["LAB_DSN_STORE_OWNER"], autocommit=True) as c:
        c.execute((ROOT / "eval/seed_stats.sql").read_text(encoding="utf-8"))
    await stats.answer("전체 사건은 몇 건이야?")  # 모델을 미리 로딩한다
    sets = {"개발 세트": load("questions_sql.txt"), "검증 세트": load("questions_sql_new.txt")}
    cuts = CUTS if which == "비교" else {"+ 오류 시 재작성": CUTS["+ 오류 시 재작성"]}
    out, rows = {}, {}
    for cut, how in cuts.items():
        for name, lines in sets.items():
            rows[f"{cut} / {name}"] = got = [await one(x, how) for x in lines]
            out[f"{cut} / {name}"] = tally(got)
            print(cut, "/", name, out[f"{cut} / {name}"], flush=True)
            for r in got if cut == "+ 오류 시 재작성" else []:
                if not r.get("정답 여부", True) or r.get("결과를 반환함") or not r.get("데이터 유지", True):
                    print("  X", {k: v for k, v in r.items() if k not in ("정답 여부", "데이터 유지", "결과를 반환함")}, flush=True)
    last = "+ 오류 시 재작성"
    final = {n: f"{last} / {n}" for n in sets}
    save("nl2sql", 요약={n: out[k] for n, k in final.items()}, 상세={n: rows[k] for n, k in final.items()})
    if which == "비교":
        save("nl2sql_ablation", 요약=out, 상세=rows)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "현재"))
