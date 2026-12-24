"""Azure에 만들어질 리소스를 미리 계산해 종류별 개수만 남긴다. 만들지는 않는다. 구독 ID와 이름은 결과에 넣지 않는다.

사용법: python scripts/whatif.py 첫배포.json 다음배포.json      결과는 docs/evidence/azure_whatif.txt
매개변수 파일에는 비밀번호가 들어가므로 저장소 밖에 둔다. 먼저 az login이 필요하다
"""

from __future__ import annotations

import collections
import concurrent.futures as cf
import datetime as dt
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def ask(n: int, params: str) -> dict:
    cmd = ["az", "deployment", "sub", "what-if", "--name", f"triage-whatif-{n}", "--location", "koreacentral", "--no-pretty-print"]
    r = subprocess.run([*cmd, "-f", str(ROOT / "infra/azure/main.bicep"), "-p", f"@{params}"], capture_output=True, text=True)
    if r.returncode:
        sys.exit(re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "‹가림›", r.stderr)[-800:])
    return json.loads(r.stdout)


def kind(resource_id: str) -> str:
    """마지막 공급자 아래의 리소스 종류만 남긴다. 예: Microsoft.KeyVault/vaults/secrets"""
    if "/providers/" not in resource_id:
        return "Microsoft.Resources/resourceGroups"
    space, *rest = resource_id.rsplit("/providers/", 1)[1].split("/")
    return "/".join([space, *rest[::2]])


def main() -> None:
    names = ["첫 배포(이미지 없음)", "이미지를 올린 뒤"]
    with cf.ThreadPoolExecutor() as ex:
        got = list(ex.map(ask, range(2), sys.argv[1:3]))
    out = [
        f"az deployment sub what-if  {dt.datetime.now().astimezone():%Y-%m-%d %H:%M %Z}",
        "만들지 않고 계산만 했다. 구독 ID와 리소스 이름은 뺐다.",
    ]
    for name, d in zip(names, got, strict=True):
        n = collections.Counter((c["changeType"], kind(c["resourceId"])) for c in d["changes"])
        out += ["", f"{name}: {d['status']}, 리소스 {len(d['changes'])}개, 진단 메시지 {len(d.get('diagnostics') or [])}개"]
        out += [f"  {how:7} {v:2}  {k}" for (how, k), v in sorted(n.items())]
    (ROOT / "docs/evidence/azure_whatif.txt").write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(out))


if __name__ == "__main__":
    main()
