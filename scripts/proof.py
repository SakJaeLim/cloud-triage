"""병합 전에 통과해야 하는 검사를 모두 실행하고 PASS/FAIL 표를 남긴다. 하나라도 실패하면 1로 끝난다.

사용법: python scripts/proof.py            결과는 docs/evidence/proof.txt에도 저장한다
수용 테스트는 실습 환경 둘(LAB=1, LAB=2)에 나눠 병렬로 실행한다. 환경이 꺼져 있으면 SKIP으로 표시하고 통과로 치지 않는다.
"""

from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
PY = sys.executable
SKIP_DIRS = ".venv,web/node_modules,web/dist,.models,.runtime,.runtime-2,.runtime-k8s"


def listening(*ports: int) -> bool:
    return all(socket.socket().connect_ex(("127.0.0.1", p)) == 0 for p in ports)


def lab(n: int, pick: str) -> tuple[str, dict[str, str], bool]:
    shift = 100 * (n - 1)
    on = listening(18080 + shift, 18081 + shift, 15432 + shift, 15433 + shift)
    return f'{PY} -m pytest -q -m lab -k "{pick}" -p no:cacheprovider', {"LAB": str(n)}, on


GATES: list[tuple[str, str, dict[str, str], bool]] = [
    ("Python 정적 검사(ruff)", f"{PY} -m ruff check . && {PY} -m ruff format --check .", {}, True),
    ("사례 카드 형식과 승인 목록", f"{PY} db/cards_check.py && {PY} db/load_cards.py --check", {}, True),
    ("단위 테스트", f'{PY} -m pytest -q -m "not lab and not kube" -p no:cacheprovider', {}, True),
    ("화면 테스트와 빌드", "cd web && npx vitest run && npm run -s build", {}, True),
    ("수용 테스트 R06", *lab(1, "r06")),
    ("수용 테스트 R01~R05, R07~R12", *lab(2, "not r06")),
    ("Bicep 린트", "az bicep lint --file infra/azure/main.bicep", {}, bool(shutil.which("az"))),
    ("쿠버네티스 매니페스트 생성", "kubectl kustomize infra/k8s/lab > /dev/null", {}, bool(shutil.which("kubectl"))),
    (
        "시크릿과 취약점 검사(trivy)",
        "trivy fs -q --scanners secret,vuln,misconfig --severity HIGH,CRITICAL --exit-code 1 "
        f"--ignorefile .trivyignore.yaml --skip-dirs {SKIP_DIRS} .",
        {},
        bool(shutil.which("trivy")),
    ),
    ("품질 기준(평가 결과)", f"{PY} -m eval.gate", {}, True),
]


def run(gate: tuple[str, str, dict[str, str], bool]) -> tuple[str, str, float, str]:
    name, cmd, env, on = gate
    if not on:
        return name, "SKIP", 0.0, "환경 또는 도구가 없음"
    t = time.time()
    r = subprocess.run(cmd, shell=True, cwd=ROOT, env={**os.environ, **env}, capture_output=True, text=True)  # noqa: S602
    return name, "FAIL" if r.returncode else "PASS", time.time() - t, r.stdout + r.stderr


def note(out: str) -> str:
    """결과 가운데 개수가 적힌 줄만 표에 옮긴다"""
    hits = re.findall(r"^\d+ passed.*?(?= in |$)|Tests +\d+ passed|승인 목록과 일치: \d+ 장", out, re.M)
    return ", ".join(dict.fromkeys(re.sub(r"\s+", " ", h) for h in hits))


def main() -> None:
    with cf.ThreadPoolExecutor(len(GATES)) as ex:
        got = list(ex.map(run, GATES))
    lines = [f"검사 결과 {dt.datetime.now().astimezone():%Y-%m-%d %H:%M %Z}", ""]
    lines += [f"{s}  {t:5.1f}초  {n}  {note(o) if s != 'SKIP' else o}".rstrip() for n, s, t, o in got]
    lines += ["", f"통과 {sum(s == 'PASS' for _, s, _, _ in got)} / 전체 {len(got)}"]
    text = "\n".join(lines) + "\n"
    print(text)
    f = ROOT / "docs/evidence/proof.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    for n, s, _, o in got:
        if s == "FAIL":
            print(f"── {n}\n{o[-3000:]}")
    sys.exit(any(s != "PASS" for _, s, _, _ in got))


if __name__ == "__main__":
    main()
