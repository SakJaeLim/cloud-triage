#!/bin/bash
# 단위 테스트가 실패하면 작업을 끝낼 수 없다. 한 번 막은 뒤에는 다시 막지 않아 무한 반복을 피한다
[ "$(jq -r '.stop_hook_active // false')" = true ] && exit 0
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
out=$(.venv/bin/python -m pytest -q -m "not lab and not kube" -p no:cacheprovider 2>&1) || { echo "단위 테스트 실패" >&2; tail -20 <<<"$out" >&2; exit 2; }
