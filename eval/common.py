"""평가 공통 모듈: 실습 환경 설정을 읽고, 진단을 한 번 실행하고, 결과를 eval/out에 저장한다."""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import pathlib
import platform
import statistics
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "eval/out"

from lab import ctl  # noqa: E402

os.environ["TRIAGE_RUNTIME"] = str(ctl.RT)
if (ctl.RT / "env.json").exists():
    os.environ.update(json.loads((ctl.RT / "env.json").read_text()))

from triage import config, graph, store  # noqa: E402
from triage.search import Cards, embed  # noqa: E402

flow = graph.build()


@asynccontextmanager
async def opened():
    """저장소를 열고 카드와 임베딩 모델을 미리 읽는다. 첫 실행의 로딩 시간이 결과에 섞이지 않게 한다"""
    async with store.opened() as p:
        async with p.connection() as c:
            graph.cards = await Cards.load(c)
        embed(["준비"], "query")
        yield p


async def diagnose(symptom: str, target: str | None = None) -> dict[str, Any]:
    """화면이 쓰는 것과 같은 그래프를 이 프로세스에서 실행한다"""
    t0 = time.perf_counter()
    iid, _ = await store.open_incident(symptom, target, None)
    out: dict[str, Any] = {"missing": []}
    marks: dict[str, int] = {}
    async for c in flow.astream(
        {"incident": str(iid), "symptom": symptom, "target": target, "evidence": [], "missing": []},
        stream_mode=["updates", "custom"],
        version="v2",
    ):
        if c["type"] == "custom":
            marks.setdefault(c["data"]["kind"], round((time.perf_counter() - t0) * 1000))
        else:
            for u in c["data"].values():
                out["missing"] += (u or {}).get("missing", [])
                out |= {k: v for k, v in (u or {}).items() if k != "missing"}
    ms = round((time.perf_counter() - t0) * 1000)
    f = (out.get("findings") or [None])[0]
    await store.finish(iid, "diagnosed" if f else "gave_up", target=out.get("target"), cause=f and f.cause, total_ms=ms)
    return {**out, "incident": str(iid), "ms": ms, "marks": marks, "cause": f and f.cause}


def p(values: list[float], q: float) -> float:
    """백분위수. 표본이 적으므로 보간하지 않고 실제 측정값 중 하나를 쓴다"""
    s = sorted(values)
    return s[max(0, math.ceil(len(s) * q) - 1)] if s else 0


def median(v: list[float]) -> float:
    return statistics.median(v) if v else 0


def where() -> dict[str, str]:
    """측정값과 함께 측정 조건을 기록한다"""
    chip = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip() or platform.machine()
    mem = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout.strip()
    return {
        "측정 시각": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "장비": f"{chip}, 메모리 {int(mem) // 2**30}GB" if mem else chip,
        "모델": config.MODEL,
    }


def save(name: str, **data: Any) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    f = OUT / f"{name}.json"
    f.write_text(json.dumps({"조건": where(), **data}, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    print("저장:", f.relative_to(ROOT))
