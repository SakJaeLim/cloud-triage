"""여러 사람이 같은 장애를 한꺼번에 신고할 때의 응답 시간과 정답률을 k6로 측정한다.

사용법: python -m eval.load [원인] [동시 사용자]   도우미는 BASE 주소에서 실행 중이어야 한다(기본 http://127.0.0.1:18090)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

from lab import faults

from .common import OUT, save


def main() -> None:
    cause, vus = (sys.argv[1:] + ["gateway_timeout_short", "20"][len(sys.argv) - 1 :])[:2]
    part = OUT / "part/load.json"
    part.parent.mkdir(exist_ok=True)
    env = {**os.environ, "CAUSE": cause, "VUS": vus, "SYMPTOMS": json.dumps(faults.FAULTS[cause].symptoms), "OUT": str(part)}
    faults.clear()
    faults.FAULTS[cause].inject()
    try:
        code = subprocess.run(["k6", "run", "-q", "eval/load.js"], env=env, check=False).returncode
    finally:
        faults.clear()
    save("load", 요약={"원인": cause, **json.loads(part.read_text(encoding="utf-8"))})
    sys.exit(code)


if __name__ == "__main__":
    main()
