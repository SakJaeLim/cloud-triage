#!/bin/bash
# 파일을 고친 직후 그 파일만 검사하고, 문제가 있으면 모델에게 돌려준다(코드 2)
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
file=$(jq -r '.tool_input.file_path // ""')
case "$file" in
  *.py) out=$(.venv/bin/ruff check -q "$file" 2>&1 && .venv/bin/ruff format -q --check "$file" 2>&1) ;;
  */db/cards_*.txt) out=$(.venv/bin/python db/cards_check.py 2>&1) ;;
  */web/src/*.ts | */web/src/*.tsx) out=$(cd web && npx tsc --noEmit 2>&1) ;;
  *.bicep) out=$(az bicep lint --file "$file" 2>&1) ;;
  *) exit 0 ;;
esac || { echo "$out" | tail -20 >&2; exit 2; }
