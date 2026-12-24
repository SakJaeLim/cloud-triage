# 어디서 막혔나

접속이 안 될 때 증상 한 줄을 입력하면, 요청이 지나가는 경로를 읽기 전용으로 점검해 장애 지점을 찾고 사람이 승인한 조치만 실행하는 도구입니다.

**문제**: 작은 주문 서비스에 장애를 하나씩 주입해 보니 같은 504의 원인이 방화벽, 게이트웨이 설정, 데이터베이스 인증, 연결 한도, 서버 중지까지 다섯 가지였습니다. 무엇부터 확인할지 아는 사람이 자리에 없으면 복구가 늦어집니다.

**해결**
1. 게이트웨이부터 데이터베이스까지 다섯 가지 점검을 동시에 실행하고, 15가지 규칙으로 원인을 판정합니다. 근거가 된 점검 결과를 번호로 표시합니다.
2. 비슷한 사례와 공식 문서를 찾아 확인 방법을 붙입니다. 언어 모델은 설명만 쓰고 원인은 정하지 않습니다.
3. 조치는 사람이 승인해야 실행됩니다. 실행한 뒤 같은 점검을 다시 하고, 개선되지 않으면 롤백합니다.

![진단이 끝난 화면. 게이트웨이의 타임아웃이 백엔드 처리 시간보다 짧다는 판정과 근거, 조치 제안이 표시된다](docs/images/diagnosis.png)

## 구조
![여섯 계층과 점검 대상 서비스의 관계](docs/images/architecture.svg)

주요 결정은 버린 대안과 함께 기록했습니다.

| 결정 | 기록 |
|---|---|
| 셸을 주지 않고 읽기 전용 점검 다섯 가지만 허용 | [ADR 001](docs/adr/001-five-probes.md) |
| 원인은 규칙이 정하고 모델은 설명만 작성 | [ADR 002](docs/adr/002-rules-decide.md) |
| 벡터 검색을 PostgreSQL 안에서 처리 | [ADR 003](docs/adr/003-search-in-postgres.md) |
| 저장소는 점검 대상과 분리, 서비스는 하나 | [ADR 004](docs/adr/004-separate-store.md) |
| 승인은 프롬프트가 아니라 코드와 데이터베이스에서 확인 | [ADR 005](docs/adr/005-approval-in-code.md) |
| Azure에서는 Container Apps, AKS는 조건부 | [ADR 006](docs/adr/006-container-apps.md) |
| 파인튜닝 대신 증거와 사례 검색 | [ADR 007](docs/adr/007-no-fine-tuning.md) |
| 통계 SQL은 뷰 세 개와 읽기 전용 역할로 제한 | [ADR 008](docs/adr/008-sql-behind-views.md) |
| 같은 점검은 한 번만 실행하고 모델 호출은 두 건으로 제한 | [ADR 009](docs/adr/009-share-probes.md) |

## 시연
[시연 영상 내려받기](https://github.com/SakJaeLim/cloud-triage/raw/main/docs/demo.mp4)(3분 34초, 자막, 8.7MB): 게이트웨이 타임아웃, 인덱스 누락, 쿠버네티스 selector 불일치를 진단하고 복구합니다. 틀린 토큰의 거절, 통하지 않는 조치의 롤백, 모델이 꺼졌을 때의 동작도 나옵니다.

## 측정한 결과
| | 전 | 후 |
|---|---|---|
| 원인 판정(증상 33개) | 언어 모델이 고름 25건 | 규칙이 정함 33건 |
| 20명이 동시에 신고했을 때 정답 | 60% | 100% |
| 통계 질문 실행 정확도(검증 세트) | 12/20 | 17/20 |

제안한 조치를 승인해 실행하자 로컬 장애 11가지와 쿠버네티스 장애 4가지가 모두 복구됐습니다. 원인 목록에 없는 장애 12건에는 틀린 원인을 한 번도 내지 않고 "원인을 찾지 못했습니다"라고 답했습니다. 측정 조건, 틀린 문항, 남은 위험은 [평가 보고서](docs/04_eval.md)에 있습니다.

## 실행
PostgreSQL 18(pgvector), Python 3.12, uv, Node 22가 필요합니다. Ollama가 없으면 AI 설명 대신 규칙이 만든 설명이 나옵니다.

```bash
uv sync
npm --prefix web ci && npm --prefix web run build
source .venv/bin/activate
python -m lab.ctl up                                # 점검 대상 서비스와 저장소
python -m lab.ctl triage                            # http://127.0.0.1:18090
python -m lab.faults inject gateway_timeout_short   # 장애 하나 주입
```
"월 매출 보고서만 504가 나요"라고 입력하고 진단합니다. 승인 토큰은 `.runtime/secrets/approver.txt`에 있습니다. 컨테이너와 Azure에서 실행하는 방법은 [운영 문서](docs/05_operate.md)에 있습니다.

## 검사
```bash
python scripts/proof.py     # 정적 검사, 테스트, Bicep, 취약점, 품질 기준. 하나라도 실패하면 종료 코드 1
```
마지막 실행 결과는 [docs/evidence/proof.txt](docs/evidence/proof.txt)입니다.

GitHub Actions 구성은 [ci/github-actions.yml](ci/github-actions.yml)에 있고, 아직 GitHub에서 실행하지 않았습니다. 테스트와 이미지 검사를 리눅스 컨테이너에서 실행한 결과는 [docs/evidence/linux.txt](docs/evidence/linux.txt)입니다.

## 문서
| 내용 | 위치 |
|---|---|
| 근거 자료 | [00_sources](docs/00_sources.md) |
| 요구사항과 수용기준 12개 | [01_requirements](docs/01_requirements.md) |
| 설계 | [02_design](docs/02_design.md), [결정 기록](docs/adr) |
| 작업과 추적 | [03_tasks](docs/03_tasks.md) |
| 평가 보고서 | [04_eval](docs/04_eval.md) |
| 배포, 롤백, 감시, 장애 대응 | [05_operate](docs/05_operate.md), [실행 증거](docs/evidence) |
| 영향 평가, 모델 카드, 위협 모델 | [governance](docs/governance) |
| 도구와 하네스, 회고 | [99_toolchain](docs/99_toolchain.md), [retrospective](docs/retrospective.md) |

## 한계
- 아는 원인은 15가지입니다. 목록에 없으면 원인을 찾지 못합니다.
- 조회 요청으로만 점검합니다. 저장 기능의 장애는 확인하지 못합니다.
- Azure에는 배포하지 않았습니다. 린트와 `what-if`까지만 확인했습니다.
