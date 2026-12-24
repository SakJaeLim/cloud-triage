"""비밀 값과 개인정보를 마스킹한다. 저장, 화면, 모델 입력으로 나가는 글은 모두 여기를 거친다."""

from __future__ import annotations

import re
from typing import Any

HIDE = "‹가림›"
_RULES: list[tuple[re.Pattern[str], str]] = [
    # 연결 문자열 속 비밀번호: scheme://user:pass@host
    (re.compile(r"(?P<a>\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)(?P<s>[^\s@]+)(?P<b>@)", re.I), r"\g<a>" + HIDE + r"\g<b>"),
    # 이름=값, 이름: 값, "이름": "값"
    (
        re.compile(
            r"(?P<a>(?<![A-Za-z])(?:[A-Za-z0-9_]*(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|accountkey|token|sharedaccesskey)|비밀번호)[\"']?\s*[=:]\s*[\"']?)(?!‹)(?P<s>[^\s\"',;&}]{3,})",
            re.I,
        ),
        r"\g<a>" + HIDE,
    ),
    (re.compile(r"(?P<a>\bBearer\s+)(?P<s>[A-Za-z0-9._~+/-]{12,}=*)", re.I), r"\g<a>" + HIDE),
    (re.compile(r"(?P<a>[?&]sig=)(?P<s>[A-Za-z0-9%+/=_-]{8,})", re.I), r"\g<a>" + HIDE),
    # 형식만으로 알 수 있는 키
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"), HIDE),
    (
        re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bAKIA[0-9A-Z]{16}\b|\bxox[abpr]-[A-Za-z0-9-]{10,}"),
        HIDE,
    ),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), HIDE),
    # 개인정보
    (re.compile(r"\b01[016789][-. ]?\d{3,4}[-. ]?\d{4}\b"), "‹전화번호›"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"), "‹메일›"),
]
_KEY = re.compile(r"(?:^|_)(?:password|passwd|pwd|secret|token|key)$", re.I)


def mask(text: str) -> str:
    for rx, to in _RULES:
        text = rx.sub(to, text)
    return text


def mask_all(x: Any) -> Any:
    """dict와 list 안까지 마스킹한다. 키 이름이 비밀번호를 뜻하면 값의 형식과 상관없이 마스킹한다"""
    if isinstance(x, str):
        return mask(x)
    if isinstance(x, dict):
        return {k: (HIDE if isinstance(v, str) and v and _KEY.search(str(k)) else mask_all(v)) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [mask_all(v) for v in x]
    return x
