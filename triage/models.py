"""점검, 증거, 원인, 조치의 데이터 형식. 모델이 낸 값도 이 검증을 통과해야 쓴다."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ProbeName = Literal["name_check", "port_check", "http_check", "workload_check", "db_check"]


PROBE_KO = {"name_check": "DNS", "port_check": "포트", "http_check": "HTTP", "workload_check": "파드", "db_check": "DB"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProbeCall(Strict):
    """점검 한 번. 대상은 카탈로그(catalog.yaml)에 있는 이름만 받는다"""

    probe: ProbeName
    target: str = Field(min_length=1, max_length=40, pattern=r"^[a-z][a-z0-9-]*$")
    path: str | None = Field(default=None, max_length=120, pattern=r"^/[A-Za-z0-9/_\-.?=&]*$")
    origin: str | None = Field(default=None, max_length=120, pattern=r"^https?://[A-Za-z0-9.\-:]+$")


class Evidence(BaseModel):
    id: int = 0
    round: int = 1
    probe: ProbeName
    target: str
    ok: bool
    result: dict[str, Any]
    took_ms: int = 0

    @property
    def missed(self) -> str | None:
        """측정하지 못한 내용. 일부만 실패한 것도 알린다. 알리지 않으면 이상이 없는 것처럼 보인다"""
        if not self.ok:
            return self.result.get("error", "")
        return "점검 계정으로 상태를 조회하지 못함" if self.result.get("status_error") else None


class Finding(BaseModel):
    cause: str
    confidence: Literal["확실", "유력"]
    evidence: list[int]
    note: str
    params: dict[str, Any] = {}
    action: str | None = None  # 같은 원인이라도 상황에 따라 조치가 다를 때만 적는다


class Card(BaseModel):
    id: str
    layer: str
    cause: str
    title: str
    symptom: str
    why: str
    check_how: str
    fix: str
    url: str
    score: float = 0.0


class Proposal(BaseModel):
    """사람에게 승인을 요청하는 조치 하나"""

    action: str
    params: dict[str, Any]
    title: str
    effect: str
    undo: str
    digest: str


class Diagnosis(BaseModel):
    findings: list[Finding] = []
    cards: list[Card] = []
    missing: list[str] = []  # 실패한 점검, 응답 없는 모델처럼 빠진 것
    summary: str = ""
    summary_by: Literal["model", "template"] = "template"
    proposal: Proposal | None = None
