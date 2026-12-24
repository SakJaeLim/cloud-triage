"""증거를 문장으로 바꿔 모델에 전달하고, 모델이 쓴 설명이 그 증거를 벗어나지 않았는지 검사한다.

모델의 설명은 화면에 나가기 전에 여기를 거친다. 하나라도 걸리면 통째로 버리고 규칙이 만든 문장을 쓴다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, Field, create_model

from .causes import selector_vs_label
from .models import Evidence


class Told(BaseModel):
    summary: str = Field(max_length=500)
    evidence: list[int]


def told_shape(ids: list[int]) -> type[Told]:
    """증거 번호는 실제로 있는 것 중에서만 고를 수 있다"""
    return create_model("Told", __base__=Told, evidence=(list[Literal[tuple(ids)]], Field(min_length=1, max_length=4)))


def words(e: Evidence) -> str:
    """증거 하나를 문장으로 바꾼다. dict를 그대로 주면 작은 모델이 None 같은 값을 그대로 옮겨 적는다"""
    r = e.result
    if not e.ok:
        return "점검을 실행하지 못했다"
    ms = f", {r['ms']}ms" if r.get("ms") is not None else ""
    match e.probe:
        case "name_check":
            return f"{r['host']} 조회 결과는 {r['ip']}" if r["resolved"] else f"{r['host']} 이름을 조회했지만 IP를 찾지 못했다"
        case "port_check":
            how = {"open": "연결에 성공했다", "refused": "연결이 바로 거절됐다", "timeout": "연결에 응답이 없었다"}.get(
                r["result"], "이름이 조회되지 않아 연결을 시도하지 못했다"
            )
            return f"{r['host']}의 {r['port']}번 포트 {how}{ms}"
        case "http_check":
            who = "게이트웨이를 거친" if r["via"] == "edge" else "백엔드에 직접 보낸"
            out = f"{who} {r['path']} 요청에 " + (f"{r['status']}로 응답했다{ms}" if r["status"] else f"응답이 없었다{ms}")
            c = r.get("cors")
            return out if not c or c["ok"] else out + f". 사전 요청(OPTIONS) 응답에 {c['origin']} 출처를 허용하는 헤더가 없다"
        case "db_check":
            out = {
                "ok": "서비스 계정으로 접속됐다",
                "skipped": "서비스 계정의 접속은 확인하지 않았다",
                "auth": f"서비스 계정의 비밀번호를 거절했다({r['sqlstate']})",
                "too_many": "연결 수가 한도에 도달해 접속을 거절했다(53300)",
                "refused": "접속이 바로 거절됐다",
            }.get(r["connect"], f"접속하지 못했다({r['reason']})" if r.get("reason") else "접속하지 못했다")
            if n := r.get("connections"):
                room = n["max"] - n["reserved"]
                out += f". 일반 계정이 쓸 수 있는 연결 {room}개 중 {n['used']}개를 사용 중이고, 유휴 연결은 {n['idle']}개다"
            for b in r.get("blocked", [])[:1]:
                out += f". {b['pid']}번 세션이 {b['blocker']}번 세션의 잠금을 {b['seconds']}초째 기다린다"
            for q in [q for q in r.get("slow", []) if q.get("seq_scan")][:1]:
                read = f"{q['rows_read']:,}행을 읽어 {q['rows_kept']:,}행만 쓰는 쿼리가 평균 {q['mean_ms']:.0f}ms 걸린다"
                out += f". {q['table']} 테이블에서 {read}"
            return out
        case _:
            pods = "; ".join(
                f"{p['name']} {pod_state(p)}, 재시작 {p['restarts']}번, 메모리 제한 {p['mem_limit'] or '없음'}" for p in r["pods"][:3]
            )
            log = " / ".join(r["events"][-2:]) or "없음"
            link = f"Service에 연결된 엔드포인트 {r['endpoints']}개" + ("" if r["endpoints"] else f". {selector_vs_label(r)}")
            return f"파드 {len(r['pods'])}개({pods}). {link}. 최근 이벤트: {log}"


def pod_state(p: dict) -> str:
    """대기 사유와 직전 종료 사유는 서로 다른 단서다. CrashLoopBackOff만 보여 주면 OOMKilled를 놓친다"""
    return "Ready" if p["ready"] else ", 직전 종료 ".join(filter(None, (p["waiting"], p["last_exit"]))) or "Ready 아님"


NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*([천만억])?")
UNIT = {"천": 1_000, "만": 10_000, "억": 100_000_000}
URL = re.compile(r"https?://[^\s\"'`)>\],]+")
COMMAND = re.compile(r"`|\b(?:rm|drop|delete|truncate|kubectl|sudo|curl|docker|psql)\b", re.I)


def numbers(text: str) -> list[tuple[float, float]]:
    """문장 속 숫자와 그 숫자가 표기된 자릿수의 크기. '150만'은 (1500000, 10000), '86.5'는 (86.5, 0.1)"""
    out = []
    for n, u in NUM.findall(text):
        n = n.rstrip(",")
        digits = len(n.partition(".")[2])
        out.append((float(n.replace(",", "")) * UNIT.get(u, 1), UNIT.get(u, 1) / 10**digits))
    return out


def backed(text: str, facts: Iterable[float]) -> bool:
    """표기된 자릿수까지 반올림했을 때 같아지는 사실이 하나라도 있어야 한다"""
    facts = list(facts)
    return all(any(abs(f - n) <= step / 2 * 1.0001 for f in facts) for n, step in numbers(text))


def squash(s: str) -> str:
    return re.sub(r"[\W_]+", "", s)


def honest(t: Told, ids: set[int], facts: str, seen: str = "", told: Iterable[str] = ()) -> str | None:
    """믿을 수 있으면 None, 아니면 버리는 이유. facts는 숫자를 대조할 글이고 seen은 우리 점검이 기록한 글이다.
    URL은 seen에 있는 것만 허용한다. 신고 글이나 서버 응답에 섞인 URL을 화면이 안내하는 일을 막는다.
    told는 화면에 이미 있는 문장(신고 글, 판정)이다. 그대로 되풀이한 글은 설명이 아니다"""
    if any(squash(t.summary) in squash(x) for x in told):
        return "신고 글이나 판정을 그대로 반복함"
    if not t.evidence or not set(t.evidence) <= ids:
        return "존재하지 않는 증거 번호를 인용함"
    if any(u.rstrip(".") not in seen for u in URL.findall(t.summary)):
        return "점검 결과에 없는 URL을 적음"
    if COMMAND.search(t.summary):
        return "명령을 적음"
    if not backed(URL.sub(" ", t.summary), [n for n, _ in numbers(facts)] + [float(i) for i in ids]):
        return "증거에 없는 숫자를 적음"
    return None
