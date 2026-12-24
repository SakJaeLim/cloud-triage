# 00. 근거 자료

문서와 코드에 적은 사실이 어디서 왔는지 모았습니다. 확인일은 모두 2026-12-23~24입니다. 직접 측정한 것은 "측정"으로 표시했습니다.

## 설계에 쓴 사실
| 사실 | 쓰인 곳 | 출처 |
|---|---|---|
| 요구사항 문장의 다섯 유형(상시, 사건, 상태, 원치 않는 동작, 선택) | `01_requirements.md` | [EARS](https://alistairmavin.com/ears/) |
| `EXPLAIN (GENERIC_PLAN)`은 매개변수가 있는 쿼리의 계획을 실행 없이 보여 준다 | `triage/probes.py` | [PostgreSQL 18 EXPLAIN](https://www.postgresql.org/docs/18/sql-explain.html) |
| `reserved_connections`로 남겨 둔 연결은 `pg_use_reserved_connections` 역할이 쓸 수 있다 | `db/03_target_roles.sql` | [연결 설정](https://www.postgresql.org/docs/18/runtime-config-connection.html), [미리 정의된 역할](https://www.postgresql.org/docs/18/predefined-roles.html) |
| 다른 계정의 세션 정보는 대부분 null로 나온다. `pg_read_all_stats` 역할이 있으면 보인다 | 유휴 세션을 골라 종료하는 조치 역할의 권한 | [통계 뷰](https://www.postgresql.org/docs/18/monitoring-stats.html), 측정 |
| `GRANT 역할 WITH INHERIT FALSE, SET TRUE`는 `SET ROLE`을 하기 전까지 권한이 생기지 않는다 | 조치 역할이 인덱스를 만들 때만 소유자로 전환 | [GRANT](https://www.postgresql.org/docs/18/sql-grant.html), 측정 |
| `CREATE INDEX CONCURRENTLY`는 쓰기를 막지 않는 대신 트랜잭션 안에서 실행할 수 없다 | `create_index` | [CREATE INDEX](https://www.postgresql.org/docs/18/sql-createindex.html) |
| 벡터를 PostgreSQL 안에서 HNSW 인덱스로 검색한다 | `db/01_schema.sql` | [pgvector](https://github.com/pgvector/pgvector) |
| 질문에는 `query:`, 문서에는 `passage:`를 붙여 임베딩한다 | `triage/search.py` | [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small) |
| 순위 합치기 상수 k=60 | `triage/search.py` | [RRF 논문(SIGIR 2009)](https://dl.acm.org/doi/10.1145/1571941.1572114) |
| `format`에 JSON 스키마를 넣으면 응답 형식이 고정된다 | `triage/llm.py` | [Ollama 구조화된 출력](https://docs.ollama.com/capabilities/structured-outputs) |
| 이 모델에서는 `think: false`를 함께 보내야 `format`이 적용된다(Ollama 0.40.25) | `triage/llm.py` | 측정. 보내지 않으면 16.4초 뒤 일반 문장이 왔고, 보내면 4.7~5.9초에 JSON이 왔다 |
| `Send`로 노드를 여러 개 병렬 실행하고 `operator.add`로 결과를 합친다 | `triage/graph.py` | [LangGraph](https://docs.langchain.com/oss/python/langgraph/use-graph-api) |
| POST 요청에도 SSE로 응답할 수 있다 | `triage/api.py` | [FastAPI SSE](https://fastapi.tiangolo.com/tutorial/server-sent-events/) |
| 서킷 브레이커, 벌크헤드, 보상 트랜잭션, 아웃박스 | `triage/llm.py`, `probes.py`, `fix.py`, `outbox.py` | Azure 아키텍처 센터: [서킷 브레이커](https://learn.microsoft.com/en-us/azure/architecture/patterns/circuit-breaker), [벌크헤드](https://learn.microsoft.com/en-us/azure/architecture/patterns/bulkhead), [보상 트랜잭션](https://learn.microsoft.com/en-us/azure/architecture/patterns/compensating-transaction), [아웃박스](https://learn.microsoft.com/en-us/azure/architecture/databases/guide/transactional-outbox-cosmos) |

## Azure와 쿠버네티스
| 사실 | 쓰인 곳 | 출처 |
|---|---|---|
| 워크로드 프로필 환경은 위임된 /27 이상의 전용 서브넷이 필요하다 | `network.bicep`의 `app` 서브넷 /26 | [Container Apps 사용자 지정 VNet](https://learn.microsoft.com/en-us/azure/container-apps/custom-virtual-networks) |
| 리비전 레이블과 트래픽 비율로 새 버전을 나눠 배포한다 | `app.bicep`, `05_operate.md` | [블루-그린 배포](https://learn.microsoft.com/en-us/azure/container-apps/blue-green-deployment) |
| 서버리스 GPU를 지원하는 지역 목록에 한국 중부가 없다 | 모델을 CPU로 실행하는 구성 | [서버리스 GPU](https://learn.microsoft.com/en-us/azure/container-apps/gpu-serverless-overview) |
| 영역 중복 구성은 자기 서브넷 안에서 5432 통신이 허용돼야 한다 | `network.bicep`의 `postgres-replication` 규칙 | [PostgreSQL 유연한 서버 네트워킹](https://learn.microsoft.com/en-us/azure/postgresql/network/concepts-networking-private) |
| B1ms의 사용자 연결은 35개, D2ds_v5는 844개 | 연결 풀 크기, 경고 기준 | [PostgreSQL 한도](https://learn.microsoft.com/en-us/azure/postgresql/configure-maintain/concepts-limits) |
| 준비 상태 실패는 트래픽 제외, 활성 상태 실패는 재시작으로 이어진다 | `/healthz`와 `/readyz`를 나눔 | [쿠버네티스 프로브](https://kubernetes.io/docs/concepts/configuration/liveness-readiness-startup-probes/) |
| `resourceNames`로 특정 리소스에만 권한을 준다 | `rbac.yaml` | [RBAC](https://kubernetes.io/docs/reference/access-authn-authz/rbac/) |

## 보안과 거버넌스
| 사실 | 쓰인 곳 | 출처 |
|---|---|---|
| 프롬프트 인젝션, 과도한 권한, 잘못된 정보 | `governance/threat-model.md` | [OWASP LLM Top 10](https://genai.owasp.org/llm-top-10/) |
| 고영향 AI의 정의와 투명성 의무(2026-01-22 시행) | `governance/impact.md` | [인공지능기본법](https://www.law.go.kr/법령/인공지능발전과신뢰기반조성등에관한기본법) |
| 훅은 종료 코드 2일 때만 차단한다 | `.claude/hooks` | [Claude Code 훅](https://code.claude.com/docs/en/hooks) |

## 사례 카드
사례 카드 61장은 PostgreSQL, 쿠버네티스, Microsoft Learn, nginx, Docker, MDN, FastAPI, uvicorn, psycopg, Ollama의 공식 문서를 근거로 직접 썼습니다. 카드마다 해당 문서의 주소가 있습니다. 문서의 문장을 옮기지 않고 증상, 원인, 확인 방법, 해결 방법으로 다시 정리했습니다.

## 라이선스
| 구성 요소 | 라이선스 |
|---|---|
| Qwen3-4B-Instruct-2507(unsloth의 GGUF 변환본) | Apache 2.0 |
| multilingual-e5-small | MIT. ONNX 변환본(Xenova)에는 라이선스 표기가 따로 없음 |
| LangGraph, FastAPI, pydantic, sqlglot, onnxruntime, React, Vite, vitest | MIT |
| fastembed, TypeScript | Apache 2.0 |
| uvicorn, httpx | BSD 3-Clause |
| psycopg | LGPL 3.0(라이브러리로 사용) |
| PostgreSQL, pgvector | PostgreSQL License |
