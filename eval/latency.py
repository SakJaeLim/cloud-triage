"""응답 시간 평가: 진단 한 건의 단계별 시간과, 동시에 여러 건이 들어올 때 늘어나는 시간을 측정한다.

사용법: python -m eval.latency      모델을 쓰는 다른 작업이 없을 때 실행한다
"""

from __future__ import annotations

import asyncio
import time

from .common import diagnose, median, opened, p, save

STEPS = {"plan": "계획", "numbered": "점검", "findings": "판정", "cards": "사례 검색", "summary": "설명", "proposal": "조치 제안"}


def spread(v: list[float]) -> dict:
    return {"중앙값": round(median(v)), "p95": round(p(v, 0.95)), "최대": round(max(v)), "표본": len(v)}


async def main() -> None:
    from lab import faults

    faults.clear()
    await asyncio.to_thread(faults.FAULTS["gateway_timeout_short"].inject)
    s = faults.FAULTS["gateway_timeout_short"].symptoms
    try:
        async with opened():
            await diagnose(s[0])  # 모델을 미리 로딩한다
            solo = [await diagnose(s[i % len(s)]) for i in range(12)]
            crowd = {}
            for n in (3, 5):
                t = time.perf_counter()
                got = await asyncio.gather(*(diagnose(s[i % len(s)]) for i in range(n)))
                crowd[f"동시 {n}건"] = spread([r["ms"] for r in got]) | {
                    "판정까지": round(median([r["marks"]["findings"] for r in got])),
                    "전체 완료": round((time.perf_counter() - t) * 1000),
                    "정답": sum(r["cause"] == "gateway_timeout_short" for r in got),
                }
    finally:
        faults.clear()
    steps = {name: round(median([r["marks"][k] for r in solo if k in r["marks"]])) for k, name in STEPS.items()}
    out = {"단건_ms": spread([r["ms"] for r in solo]), "단계별 완료 시각_ms": steps, "동시 요청_ms": crowd}
    for k, v in out.items():
        print(k, v)
    save("latency", 요약=out)


if __name__ == "__main__":
    asyncio.run(main())
