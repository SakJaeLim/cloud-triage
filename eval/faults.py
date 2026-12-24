"""장애를 주입하고 진단이 그 원인을 1순위로 찾는지 평가한다. 장애마다 표현이 다른 증상 글 세 가지를 쓴다.

사용법: python -m eval.faults [홀수|짝수]      실습 환경 두 개에서 병렬로 실행하려면 LAB=2로 짝수를 실행한다
       LAB=k8s python -m eval.faults 쿠버네티스
       python -m eval.faults 합치기
"""

from __future__ import annotations

import asyncio
import json
import sys

from triage.honest import words

from .common import OUT, ctl, diagnose, median, opened, p, save


async def main(part: str) -> None:
    if ctl.KUBE:
        from lab import kube_faults as faults
    else:
        from lab import faults
    mine = [f for i, f in enumerate(faults.FAULTS.values()) if part in ("모두", "쿠버네티스") or i % 2 == (part == "짝수")]
    rows = []
    async with opened():
        for f in mine:
            for i, s in enumerate(f.symptoms):
                await asyncio.to_thread(faults.clear)
                await asyncio.to_thread(f.inject)
                r = await diagnose(s)
                rows.append(
                    {
                        "주입한 장애": f.cause,
                        "증상 번호": i + 1,
                        "증상": s,
                        "진단 결과": r["cause"] or ("대상 질문" if r.get("question") else "원인 미확인"),
                        "정답": r["cause"] == f.cause,
                        "ms": r["ms"],
                        "판정까지_ms": r["marks"].get("findings"),
                        "설명 작성": r.get("summary_by"),
                        "설명": r.get("summary"),
                        "확인 못 한 항목": r["missing"],
                        "증거": [f"{e.probe}({e.target}): {words(e)}" for e in r.get("saved", [])],
                    }
                )
                print(("O" if rows[-1]["정답"] else "X"), f.cause, i + 1, rows[-1]["진단 결과"], r["ms"], r.get("summary_by"), flush=True)
        await asyncio.to_thread(faults.clear)
    (OUT / "part").mkdir(parents=True, exist_ok=True)
    (OUT / f"part/faults-{part}-{ctl.N}.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")


def merge() -> None:
    rows = [r for f in sorted((OUT / "part").glob("faults-*.json")) for r in json.loads(f.read_text(encoding="utf-8"))]
    ms = [r["ms"] for r in rows]
    n = {c: sum(r["정답"] for r in rows if r["주입한 장애"] == c) for c in dict.fromkeys(r["주입한 장애"] for r in rows)}
    save(
        "faults",
        요약={
            "정답": f"{sum(r['정답'] for r in rows)}/{len(rows)}",
            "정확도": round(sum(r["정답"] for r in rows) / len(rows), 3),
            "장애별 정답": n,
            "AI 설명 채택": f"{sum(r['설명 작성'] == 'model' for r in rows)}/{len(rows)}",
            "소요 시간 중앙값_ms": median(ms),
            "소요 시간 p95_ms": p(ms, 0.95),
            "판정까지 중앙값_ms": median([r["판정까지_ms"] for r in rows if r["판정까지_ms"]]),
        },
        상세=rows,
    )


if __name__ == "__main__":
    a = sys.argv[1] if len(sys.argv) > 1 else "모두"
    merge() if a == "합치기" else asyncio.run(main(a))
