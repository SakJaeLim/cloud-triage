#!/bin/bash
# 명령을 실행하기 전에 검사한다. 차단 코드는 2다. 1로 끝나면 훅의 오류로 처리되어 명령이 그대로 실행된다
input=$(cat)
cmd=$(jq -er '.tool_input.command' <<<"$input" 2>/dev/null) || { echo "차단: 훅 입력을 읽지 못했습니다" >&2; exit 2; }
deny() { echo "차단: $1" >&2; exit 2; }
has() { grep -Eiq -- "$1" <<<"$cmd"; }

has 'load_cards\.py.*--approve' && deny "사례 카드는 사람이 변경 내용을 검토한 뒤에 승인합니다"
has 'az +(deployment +[a-z]+ +create|group +delete|resource +delete|containerapp +(up|create|delete))' && deny "Azure 리소스는 만들거나 삭제하지 않습니다. what-if까지만 실행하세요"
has '\b(drop +(table|schema|database|role|owned)|truncate +(table +)?[a-z])' && deny "데이터를 삭제하는 SQL입니다. 실습 환경은 python -m lab.ctl wipe로 다시 만드세요"
has 'git +push .*(--force|-f\b)' && deny "강제 푸시는 다른 사람의 커밋을 지울 수 있습니다"
has '\brm +-[a-z]*r' && deny "폴더 삭제는 대상을 사람에게 확인한 뒤에 실행합니다"
has '(\.runtime[^ ]*/(secrets|env\.json|kube)|(^|[ /])\.env( |$|;))' && deny "시크릿 파일입니다. 값이 필요한 코드는 환경 변수로 읽으세요"
exit 0
