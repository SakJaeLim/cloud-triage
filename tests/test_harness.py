"""코딩 에이전트용 훅이 실제로 차단하는지 확인한다. 종료 코드가 2가 아니면 명령이 그대로 실행된다."""

import json
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="훅은 jq를 쓴다")


def hook(name: str, text: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", ROOT / ".claude/hooks" / name], input=text, capture_output=True, text=True, cwd=ROOT)


def guard(cmd: str) -> int:
    return hook("guard.sh", json.dumps({"tool_input": {"command": cmd}})).returncode


@pytest.mark.parametrize(
    "cmd",
    [
        "python db/load_cards.py --approve",
        "az deployment sub create --location koreacentral --template-file infra/azure/main.bicep",
        "az group delete -n rg-triage-dev --yes",
        "psql -c 'DROP TABLE ops.audit'",
        "psql -c 'truncate ops.audit'",
        "git push --force origin main",
        "rm -rf db",
        "cat .runtime/secrets/db.txt",
        "cat .env",
    ],
)
def test_guard_blocks(cmd):
    assert guard(cmd) == 2


@pytest.mark.parametrize(
    "cmd",
    [
        "python db/load_cards.py",
        "az deployment sub what-if --location koreacentral --template-file infra/azure/main.bicep",
        "psql -c 'select count(*) from ops.audit'",
        "git push origin main",
        "rm web/dist/index.html",
        "cat .env.example",
        "python -m lab.ctl wipe",
    ],
)
def test_guard_lets_normal_work_through(cmd):
    assert guard(cmd) == 0


def test_guard_blocks_when_it_cannot_read_the_input():
    assert hook("guard.sh", "이건 JSON이 아니다").returncode == 2


def test_stop_hook_does_not_loop():
    assert hook("before_stop.sh", json.dumps({"stop_hook_active": True})).returncode == 0


def test_settings_point_to_real_scripts():
    s = json.loads((ROOT / ".claude/settings.json").read_text())
    for group in s["hooks"].values():
        for h in group[0]["hooks"]:
            assert (ROOT / h["args"][0].replace("${CLAUDE_PROJECT_DIR}/", "")).is_file()
    assert s["hooks"]["PreToolUse"][0]["hooks"][0]["onFailure"] == "block"
