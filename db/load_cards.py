"""사례 카드를 승인 목록과 비교하고 적재한다. 사용법: python db/load_cards.py [--approve | --check]

누군가 카드 파일을 몰래 바꾸면 도우미가 잘못된 조치를 출처까지 붙여 안내하게 된다(데이터 오염 공격).
그래서 카드마다 SHA-256 해시를 cards.lock.json에 기록하고, 해시가 다르거나 목록에 없는 카드가 하나라도 있으면 적재하지 않는다.
해시는 사람이 변경 내용을 검토한 뒤 --approve로만 갱신한다. --check는 비교만 하고 적재하지 않는다(CI).
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys

import psycopg

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from cards_check import cards  # noqa: E402

from triage.search import embed, tokens, vec  # noqa: E402

LOCK = HERE / "cards.lock.json"
COLS = ("id", "layer", "cause", "title", "symptom", "why", "check_how", "fix", "url")
ALL = (*COLS, "sha256", "tokens", "emb")
UPSERT = f"""insert into kb.card({", ".join(ALL)}) values ({", ".join(["%s"] * (len(ALL) - 1))}, %s::vector)
on conflict (id) do update set {", ".join(f"{k} = excluded.{k}" for k in ALL[1:])}"""  # noqa: S608


def print_of(c: dict) -> str:
    return hashlib.sha256(json.dumps([c[k] for k in COLS], ensure_ascii=False).encode()).hexdigest()


def main() -> None:
    cs = list(cards())
    now = {c["id"]: print_of(c) for c in cs}
    if "--approve" in sys.argv:
        LOCK.write_text(json.dumps(now, indent=0, sort_keys=True) + "\n")
        print("승인 목록에 기록:", len(now), "장")
        return
    ok = json.loads(LOCK.read_text())
    if bad := sorted(k for k in now.keys() | ok.keys() if now.get(k) != ok.get(k)):
        sys.exit(f"승인하지 않은 카드가 있어 적재하지 않습니다: {', '.join(bad)}")
    if "--check" in sys.argv:
        print("승인 목록과 일치:", len(now), "장")
        return
    with psycopg.connect(os.environ["TRIAGE_DSN_APP"]) as c:
        have = dict(c.execute("select id, sha256 from kb.card").fetchall())
        new = [x for x in cs if have.get(x["id"]) != now[x["id"]]]
        if new:
            vs = embed([f"{x['title']}. {x['symptom']} {x['why']}" for x in new], "passage")
            for x, v in zip(new, vs, strict=True):
                t = tokens(f"{x['title']} {x['title']} {x['symptom']} {x['why']} {x['check_how']}")  # 제목은 두 번 넣어 가중치를 준다
                c.execute(UPSERT, (*(x[k] for k in COLS), now[x["id"]], t, vec(v)))
        print("새로 적재한 카드", len(new), "전체", c.execute("select count(*) from kb.card").fetchone()[0])


if __name__ == "__main__":
    main()
