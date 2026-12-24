"""설정. 비밀 값은 환경 변수나 시크릿 파일에서만 읽고 기본값을 두지 않는다."""

from __future__ import annotations

import os
import pathlib
from functools import lru_cache

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNTIME = pathlib.Path(os.environ.get("TRIAGE_RUNTIME", ROOT / ".runtime"))


def env(name: str, default: str | None = None) -> str:
    v = os.environ.get(name, default)
    if v is None:
        raise RuntimeError(f"환경 변수 {name}이(가) 없습니다. .env.example을 확인하세요")
    return v


@lru_cache
def catalog() -> dict:
    """점검 대상 카탈로그. 여기에 없는 이름은 점검도 조치도 하지 않는다"""
    return yaml.safe_load(pathlib.Path(env("TRIAGE_CATALOG", str(ROOT / "catalog.yaml"))).read_text(encoding="utf-8"))


def title(target: str) -> str:
    """화면에 쓰는 이름. 카탈로그의 제목에서 괄호 안의 설명은 뺀다"""
    s = catalog()["services"].get(target)
    return s["title"].split("(")[0] if s else target


def dsn(role: str) -> str:
    """역할마다 연결 문자열이 다르다: app, probe, stats, runner"""
    return env(f"TRIAGE_DSN_{role.upper()}")


def kube(role: str) -> list[str]:
    """클러스터 계정도 역할마다 다르다. probe는 읽기만, runner는 정해진 리소스의 patch만 할 수 있다. 기본 kubeconfig는 쓰지 않는다"""
    return ["--kubeconfig", env(f"TRIAGE_KUBE_{role.upper()}")]


OLLAMA = env("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = env("TRIAGE_MODEL", "hf.co/unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M")
