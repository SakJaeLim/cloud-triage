"""사례 카드 검색: 키워드 검색(BM25)과 벡터 검색을 따로 실행해 순위로 합친다(RRF).

오류 이름(ECONNREFUSED, 53300)은 키워드 검색이, 풀어 쓴 증상('저장만 안 끝나요')은 벡터 검색이 잘 찾는다.
점수의 단위가 서로 달라 더하지 않고 순위만 쓴다.
"""

from __future__ import annotations

import asyncio
import collections
import math
import os
import re
from functools import lru_cache

import psycopg

from .config import ROOT
from .models import Card

K1, B, RRF_K = 1.2, 0.75, 60
LAT = re.compile(r"[a-z0-9][a-z0-9_.+-]*[a-z0-9]|[a-z0-9]")
HAN = re.compile(r"[가-힣]+")
STOP = {"the", "is", "to", "for", "of", "on", "in", "and", "not", "no", "a", "an"}


def tokens(s: str) -> list[str]:
    """영문과 숫자는 단어로, 한글은 두 글자씩 자른다(bigram). 조사가 달라도('연결이', '연결을') 겹치는 토큰이 남는다"""
    s = s.lower()
    out = [w for w in LAT.findall(s) if w not in STOP]
    for w in HAN.findall(s):
        out += [w] if len(w) == 1 else [w[i : i + 2] for i in range(len(w) - 1)]
    return out


class BM25:
    def __init__(self, docs: dict[str, list[str]]):
        self.tf = {k: collections.Counter(v) for k, v in docs.items()}
        self.len = {k: len(v) for k, v in docs.items()}
        self.avg = sum(self.len.values()) / max(1, len(docs))
        df = collections.Counter(t for c in self.tf.values() for t in c)
        self.idf = {t: math.log(1 + (len(docs) - n + 0.5) / (n + 0.5)) for t, n in df.items()}

    def top(self, q: str, n: int = 20) -> list[str]:
        s = {}
        for k, tf in self.tf.items():
            v = sum(self.idf[t] * tf[t] * (K1 + 1) / (tf[t] + K1 * (1 - B + B * self.len[k] / self.avg)) for t in set(tokens(q)) if t in tf)
            if v > 0:
                s[k] = v
        return sorted(s, key=lambda k: (-s[k], k))[:n]


def rrf(*ranks: list[str]) -> list[tuple[str, float]]:
    s: collections.Counter[str] = collections.Counter()
    for r in ranks:
        for i, k in enumerate(r):
            s[k] += 1 / (RRF_K + i + 1)
    return sorted(s.items(), key=lambda x: (-x[1], x[0]))


@lru_cache
def embedder():
    """다국어 e5-small의 8비트 양자화 버전(약 120MB). fastembed 기본 목록에 없는 모델이라 직접 등록해 쓴다"""
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType

    name = "Xenova/multilingual-e5-small"
    TextEmbedding.add_custom_model(
        model=name,
        pooling=PoolingType.MEAN,
        normalization=True,
        sources=ModelSource(hf=name),
        dim=384,
        model_file="onnx/model_quantized.onnx",
    )
    where = {"cache_dir": os.environ.get("FASTEMBED_CACHE", str(ROOT / ".models")), "threads": 2}
    try:
        return TextEmbedding(name, local_files_only=True, **where)  # 캐시가 있으면 네트워크에 접속하지 않는다
    except ValueError:
        return TextEmbedding(name, **where)


def embed(texts: list[str], kind: str) -> list[list[float]]:
    """e5는 질문과 문서에 서로 다른 접두어(query, passage)를 붙여야 한다"""
    return [v.tolist() for v in embedder().embed([f"{kind}: {t}" for t in texts])]


def vec(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


class Cards:
    """카드 본문은 메모리에 두고(수십 장), 벡터 거리는 pgvector로 계산한다"""

    def __init__(self, rows: list[dict]):
        self.by = {r["id"]: Card(**{k: r[k] for k in Card.model_fields if k in r}) for r in rows}
        self.bm = BM25({r["id"]: r["tokens"] for r in rows})

    @classmethod
    async def load(cls, c: psycopg.AsyncConnection) -> Cards:
        cur = await c.execute("select id, layer, cause, title, symptom, why, check_how, fix, url, tokens from kb.card order by id")
        cols = [d.name for d in cur.description]
        return cls([dict(zip(cols, r, strict=True)) for r in await cur.fetchall()])

    async def by_meaning(self, c: psycopg.AsyncConnection, q: str, n: int = 20) -> list[str]:
        v = await asyncio.to_thread(embed, [q], "query")  # 임베딩을 계산하는 동안 다른 요청이 멈추지 않게 스레드에서 실행한다
        cur = await c.execute("select id from kb.card order by emb <=> %s::vector limit %s", (vec(v[0]), n))
        return [r[0] for r in await cur.fetchall()]

    async def find(self, c: psycopg.AsyncConnection, q: str, causes: list[str] = (), n: int = 4) -> list[Card]:
        """판정된 원인의 카드를 먼저 넣고, 남는 자리를 증상이 비슷한 카드로 채운다"""
        ranked = rrf(self.bm.top(q), await self.by_meaning(c, q))
        first = [(k, s) for k, s in ranked if self.by[k].cause in causes]
        have = {k for k, _ in first}
        first += [(k, 0.0) for k, v in self.by.items() if v.cause in causes and k not in have]
        rest = [(k, s) for k, s in ranked if k not in {x for x, _ in first}]
        keep = first[: max(2, n - 2)] + rest if first else rest
        return [self.by[k].model_copy(update={"score": round(s, 5)}) for k, s in keep[:n]]
