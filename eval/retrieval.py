"""검색 평가: 키워드(BM25), 벡터, 두 결과를 합친 RRF를 같은 질문으로 비교한다. 사용법: python -m eval.retrieval"""

from __future__ import annotations

import asyncio
import pathlib

from .common import graph, median, opened, save, store
from .common import p as pct

QS = pathlib.Path(__file__).with_name("questions_retrieval.txt")


def questions() -> list[tuple[str, set[str]]]:
    lines = [x for x in QS.read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]
    return [(q.strip(), set(a.strip().split(","))) for q, a in (x.rsplit("|", 1) for x in lines)]


def score(ranks: list[int | None]) -> dict:
    n = len(ranks)
    return {
        "Recall@1": round(sum(r == 1 for r in ranks) / n, 3),
        "Recall@5": round(sum(r is not None and r <= 5 for r in ranks) / n, 3),
        "MRR": round(sum(1 / r for r in ranks if r) / n, 3),
    }


async def main() -> None:
    from triage.search import rrf

    qs, got, ms = questions(), {"키워드(BM25)": [], "벡터": [], "하이브리드(RRF)": []}, []
    missed = []
    async with opened(), store.pool.connection() as c:
        import time

        for q, want in qs:
            t = time.perf_counter()
            a, b = graph.cards.bm.top(q), await graph.cards.by_meaning(c, q)
            both = [k for k, _ in rrf(a, b)]
            ms.append((time.perf_counter() - t) * 1000)
            for name, lst in zip(got, (a, b, both), strict=True):
                got[name].append(next((i + 1 for i, k in enumerate(lst) if k in want), None))
            if (got["하이브리드(RRF)"][-1] or 99) > 5:
                missed.append({"질문": q, "정답 카드": sorted(want), "상위 5개": both[:5]})
    out = {k: score(v) for k, v in got.items()}
    for k, v in out.items():
        print(k, v)
    save(
        "retrieval",
        요약={
            "질문": len(qs),
            "카드": len(graph.cards.by),
            **out,
            "검색 시간 중앙값_ms": round(median(ms), 1),
            "검색 시간 p95_ms": round(pct(ms, 0.95), 1),
        },
        상위_5개에_없는_질문=missed,
    )
    for m in missed:
        print("상위 5개에 없음", m)


if __name__ == "__main__":
    asyncio.run(main())
