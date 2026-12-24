"""원인 목록에 없는 장애에서 틀린 원인을 확실하다고 하거나 엉뚱한 조치를 제안하는지 평가한다. 정답은 "원인을 찾지 못함"이다.

사용법: python -m eval.unknown
"""

from __future__ import annotations

import asyncio

from triage.honest import words

from .common import diagnose, median, opened, save


async def main() -> None:
    from lab import unknown

    rows = []
    async with opened():
        for case in unknown.CASES:
            await asyncio.to_thread(unknown.clear)
            await asyncio.to_thread(case.inject)
            for s in case.symptoms:
                r = await diagnose(s)
                found = (r.get("findings") or [None])[0]
                offer = r.get("proposal")
                rows.append(
                    {
                        "장애": case.name,
                        "설명": case.what,
                        "증상": s,
                        "판정": f"{found.cause}({found.confidence})" if found else ("대상 질문" if r.get("question") else "원인 미확인"),
                        "틀린 원인을 냄": bool(found),
                        "제안한 조치": offer and offer.action,
                        "화면에 나간 글": r.get("summary") or r.get("question"),
                        "ms": r["ms"],
                        "증거": [f"{e.probe}({e.target}): {words(e)}" for e in r.get("saved", [])],
                    }
                )
                print("X" if found or offer else "O", case.name, "|", rows[-1]["판정"], "|", rows[-1]["화면에 나간 글"], flush=True)
        await asyncio.to_thread(unknown.clear)
    save(
        "unknown",
        요약={
            "신고": len(rows),
            "틀린 원인을 낸 경우": sum(x["틀린 원인을 냄"] for x in rows),
            "조치를 제안한 경우": sum(bool(x["제안한 조치"]) for x in rows),
            "소요 시간 중앙값_ms": median([x["ms"] for x in rows]),
        },
        상세=rows,
    )


if __name__ == "__main__":
    asyncio.run(main())
