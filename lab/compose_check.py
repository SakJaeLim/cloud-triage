"""컨테이너 이미지로 실행한 도우미가 진단, 승인, 조치, 재점검을 끝까지 하는지 확인한다.

사용법: python -m lab.ctl up 뒤에 python -m lab.compose_check [up|check|down]      결과는 docs/evidence/container.txt
컨테이너에서는 이 컴퓨터를 host.docker.internal로 부른다. 비밀번호는 실행할 때마다 새로 만들고 .runtime에만 둔다.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time

import httpx
import yaml

from . import ctl, faults

URL = "http://127.0.0.1:8090"
ENV, CATALOG, MORE = (ctl.RT / f for f in ("compose.env", "catalog.compose.yaml", "compose.lab.yaml"))
COMPOSE = ["docker", "compose", "--env-file", str(ENV), "-f", "compose.yaml", "-f", str(MORE)]


def write() -> None:
    e = json.loads((ctl.RT / "env.json").read_text())
    seen = lambda k: re.sub(r"@[^:/]+:", "@host.docker.internal:", e[k])  # 컨테이너에서 본 주소
    token = (ctl.RT / "secrets/approver.txt").read_text().strip()
    values = {f"STORE_{k}_PASSWORD": secrets.token_urlsafe(24) for k in ("OWNER", "APP", "STATS")} | {
        "TRIAGE_DSN_PROBE": seen("TRIAGE_DSN_PROBE"),
        "TRIAGE_DSN_RUNNER": seen("TRIAGE_DSN_RUNNER"),
        "TRIAGE_APPROVERS": f"oncall:{hashlib.sha256(token.encode()).hexdigest()}",
    }
    ENV.touch(0o600)
    ENV.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
    cat = yaml.safe_load((ctl.ROOT / "catalog.yaml").read_text(encoding="utf-8"))
    for s in cat["services"].values():
        s["host"] = "host.docker.internal"
    CATALOG.write_text(yaml.safe_dump(cat, allow_unicode=True, sort_keys=False), encoding="utf-8")
    MORE.write_text(yaml.safe_dump({"services": {"app": {"volumes": [f"{CATALOG}:/app/catalog.yaml:ro"]}}}), encoding="utf-8")


def compose(*a: str) -> str:
    return subprocess.run([*COMPOSE, *a], cwd=ctl.ROOT, check=True, capture_output=True, text=True).stdout


def events(url: str, body: dict | None, **k) -> list[tuple[str, dict]]:
    out, kind = [], ""
    with httpx.stream("POST", URL + url, json=body, timeout=90, **k) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if line.startswith("event:"):
                kind = line[6:].strip()
            elif line.startswith("data:"):
                out.append((kind, json.loads(line[5:])))
    return out


def one(cause: str) -> str:
    """장애 하나를 주입하고 진단부터 재점검까지 실행한다"""
    faults.clear()
    faults.FAULTS[cause].inject()
    try:
        got = dict(events("/api/incidents", {"symptom": faults.FAULTS[cause].symptoms[0]}))
        found = got["findings"]["findings"][0]
        assert found["cause"] == cause, found
        token = {"authorization": f"Bearer {(ctl.RT / 'secrets/approver.txt').read_text().strip()}"}
        r = httpx.post(
            URL + "/api/approvals", json={"incident": got["opened"]["incident"], "digest": got["proposal"]["digest"]}, headers=token
        )
        r.raise_for_status()
        end = events(f"/api/approvals/{r.json()['approval']}/run", None, headers=token)[-1]
        assert end[0] == "resolved", end
        said = {"model": "AI", "template": "규칙"}[got["summary"]["by"]]
        return f"PASS  {cause}: 진단 {got['done']['ms']}ms, {said} 설명, {got['proposal']['title']}, 재점검까지 {end[1]['seconds']}초"
    finally:
        faults.clear()


def check() -> None:
    t = time.time()
    while httpx.get(URL + "/readyz", timeout=3).status_code != 200 and time.time() - t < 60:
        time.sleep(1)
    ready = httpx.get(URL + "/readyz").json()
    who = compose(
        "exec", "-T", "app", "python", "-c", "import os; print(os.getuid(), os.access('/app', os.W_OK), os.path.exists('/app/lab'))"
    ).split()
    size = subprocess.run(["docker", "image", "inspect", "cloud-triage:local", "-f", "{{.Size}}"], capture_output=True, text=True).stdout
    lines = [
        f"컨테이너 실행 확인 {dt.datetime.now().astimezone():%Y-%m-%d %H:%M %Z}",
        "",
        f"이미지 크기 {int(size) / 1e6:.0f}MB, 사용자 {who[0]}, 쓰기 가능한 루트 {who[1]}, 실습 코드 포함 {who[2]}",
        f"/readyz {json.dumps(ready, ensure_ascii=False)}",
        *(one(c) for c in ("db_slow_no_index", "db_lock_wait")),
        f"감사 로그 {json.dumps(httpx.get(URL + '/api/audit').json(), ensure_ascii=False)}",
    ]
    text = "\n".join(lines) + "\n"
    print(text)
    (ctl.ROOT / "docs/evidence/container.txt").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    os.chdir(ctl.ROOT)
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("up", "all"):
        write()
        compose("up", "-d", "--wait")
    if what in ("check", "all"):
        check()
    if what in ("down", "all"):
        compose("down", "-v")
