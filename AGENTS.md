# 작업 안내

클라우드 장애 진단 도우미. 증상을 받으면 읽기 전용 점검을 실행해 원인을 판정하고, 사람이 승인한 조치만 실행한다.

## 자주 쓰는 명령
```bash
uv sync                                   # 의존성 설치
python -m lab.ctl up                      # 실습 환경 실행(PostgreSQL 둘, 주문 API, 게이트웨이)
python -m lab.ctl triage                  # 도우미 실행 또는 재시작(http://127.0.0.1:18090)
python -m pytest -m "not lab and not kube"   # 단위 테스트, 1초
LAB=2 python -m lab.ctl up                # 테스트를 나눠 실행할 두 번째 환경
python scripts/proof.py                   # 병합 전 검사 전부
```

## 어디에 무엇이 있나
| 폴더 | 내용 |
|---|---|
| `triage/` | 그래프(`graph.py`), 점검(`probes.py`), 원인 규칙(`causes.py`), 조치(`actions.py`, `fix.py`), 저장소(`store.py`), API(`api.py`) |
| `db/` | 스키마, 역할, 사례 카드와 승인 목록 |
| `lab/` | 실습 환경과 장애 주입 |
| `eval/` | 평가 코드, 질문, 결과(`out/`) |
| `infra/` | Azure Bicep, 쿠버네티스 매니페스트 |
| `docs/` | 요구사항부터 운영까지의 문서와 결정 기록 |

## 지킬 것
- 원인은 `causes.py`의 규칙이 정한다. 언어 모델의 출력으로 원인이나 조치를 바꾸지 않는다.
- 점검은 읽기만 한다. 쓰는 동작은 `actions.py`에 등록하고 승인을 거친다. 인자 값은 카탈로그나 증거에서만 가져온다.
- 새 원인을 추가할 때는 규칙, 사례 카드, 장애 주입, 증상 문장 3개, 테스트를 함께 추가한다.
- 점검이 실패한 것(`ok=False`)과 결과가 나쁜 것을 섞지 않는다. 0건과 오류도 구분한다.
- 사례 카드를 바꾸면 사람이 내용을 검토하고 `python db/load_cards.py --approve`를 실행한다. 에이전트는 실행하지 않는다.
- Azure에는 만들지 않는다. `what-if`까지만 실행한다.
- 평가 결과가 나빠졌으면 결과 파일을 그대로 커밋하고 이유를 `docs/04_eval.md`에 적는다.
- 문서와 화면은 한국어로 쓰고, 현업에서 쓰는 기술 용어는 그대로 쓴다.
