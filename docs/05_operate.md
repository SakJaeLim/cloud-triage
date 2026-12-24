# 05. 운영

## 실행하는 방법
### 이 컴퓨터에서(개발용)
PostgreSQL 18과 pgvector, Python 3.12, uv, Node 22가 필요합니다. 언어 모델은 없어도 됩니다. 없으면 규칙이 만든 설명을 표시합니다.

```bash
uv sync
npm --prefix web ci && npm --prefix web run build
python -m lab.ctl up              # PostgreSQL 둘, 주문 API, 게이트웨이
ollama pull hf.co/unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M   # 선택
python -m lab.ctl triage          # http://127.0.0.1:18090
python -m lab.faults inject gateway_timeout_short              # 장애 주입
python -m lab.faults clear                                     # 해제
```
승인 토큰은 `.runtime/secrets/approver.txt`에 만들어집니다. 끝낼 때는 `python -m lab.ctl down`, 데이터까지 지울 때는 `wipe`를 씁니다.

### 컨테이너로(서버 한 대)
```bash
cp .env.example .env              # 값을 채운다. 만드는 방법은 파일 안에 있다
docker compose up --build -d      # http://127.0.0.1:8090
```
실습 환경을 대상으로 컨테이너를 시험할 때는 `python -m lab.compose_check`를 실행합니다. 이미지 권한, `/readyz`, 진단과 복구를 확인하고 결과를 [파일](evidence/container.txt)로 남깁니다.

점검 대상은 만들지 않습니다. `catalog.yaml`에 대상의 주소를 등록하고, 대상 데이터베이스에 `db/03_target_roles.sql`을 실행해 점검용과 조치용 역할을 만듭니다.

### 쿠버네티스 실습
```bash
LAB=k8s python -m lab.kube up     # kind 클러스터에 주문 API를 배포
LAB=k8s python -m eval.faults 쿠버네티스
LAB=k8s python -m lab.kube check  # 권한과 복구 시험 16개를 실행하고 결과를 docs/evidence에 저장
LAB=k8s python -m lab.kube down
```

## 환경별 차이
| 항목 | 개발(이 컴퓨터) | 개발(Azure dev) | 운영(Azure prod) |
|---|---|---|---|
| 앱 인스턴스 | 1 | 1~2 | 2~5, 영역 중복 |
| 저장소 | 로컬 PostgreSQL | B1ms, 백업 7일 | D2ds_v5, 영역 중복, 백업 35일 |
| 시크릿 | `.runtime`의 파일(권한 600) | Key Vault와 관리 ID | Key Vault와 관리 ID |
| 언어 모델 | Ollama | 없음(규칙 설명) | CPU 4코어 또는 GPU를 지원하는 지역 |
| 로그 보관 | 파일 | 30일 | 90일 |
| 조치 승인 | 가능 | 승인자를 등록하기 전까지 제안만 | 승인자를 등록하기 전까지 제안만 |

## Azure 배포 절차
> 이 저장소에서는 린트와 `what-if`까지만 실행했습니다([결과](evidence/azure_whatif.txt)). 아래 명령으로 실제 배포를 해 본 적은 없습니다.

1. **기반 만들기**: `image`를 비우고 배포합니다. 레지스트리, VNet, 저장소, Key Vault가 만들어집니다.
   ```bash
   az deployment sub create -l koreacentral -f infra/azure/main.bicep -p @params.json
   ```
2. **이미지 올리기**: 태그는 커밋 해시로 답니다.
   ```bash
   az acr build -r <레지스트리> -t triage:$(git rev-parse --short HEAD) .
   ```
3. **앱 배포**: `image=triage:<해시>`, `revision=<해시>`를 넣어 다시 배포합니다.
4. **저장소 준비**: 스키마, 역할, 사례 카드를 넣습니다. 여러 번 실행해도 결과가 같습니다.
   ```bash
   az containerapp job start -n job-triage-setup -g rg-triage-prod
   ```
5. **확인**: `/readyz`가 200을 반환하면 트래픽을 받습니다.

### 새 버전 배포
1. `stableRevision`에 지금 운영 중인 리비전 이름을 넣고 배포합니다. 새 리비전은 `next` 레이블로 트래픽 0%에서 시작합니다.
2. `next` 레이블 주소에서 `/readyz`와 진단 한 건을 확인합니다.
3. 10%, 50%, 100% 순서로 옮기고 단계마다 10분 동안 지표를 봅니다.
   ```bash
   az containerapp ingress traffic set -n ca-triage -g rg-triage-prod --label-weight stable=90 next=10
   ```

### 롤백 기준
다음 중 하나라도 해당하면 `stable=100 next=0`으로 되돌립니다. 판단을 미루지 않도록 숫자로 정했습니다.

| 지표 | 기준 | 근거 |
|---|---|---|
| 5xx 비율 | 5분 동안 1% 초과 | 정상 상태의 부하 테스트에서는 0%였다 |
| 진단 완료 시간 p95 | 5분 동안 20초 초과 | 품질 목표. 측정값은 5.1초 |
| `/readyz` | 연속 3번 실패 | 저장소에 접속하지 못하면 진단을 기록할 수 없다 |

데이터베이스 스키마는 이전 버전도 쓸 수 있게 열을 추가하는 방식으로만 바꿉니다. 그래야 트래픽만 되돌려도 됩니다.

## 용량
| 자원 | 한도 | 정한 이유 |
|---|---|---|
| 저장소 연결 | 인스턴스당 최대 8개 | B1ms의 사용자 연결은 35개. 배포 중 인스턴스가 두 배(4개)가 돼도 32개 |
| 대상 데이터베이스 연결 | 점검 역할 6개, 조치 역할 2개 | 도우미가 대상의 연결을 소진하지 않게 데이터베이스에서 제한 |
| 같은 점검의 동시 실행 | 인스턴스당 1번 | 여러 명이 동시에 신고해도 대상에 가는 부하는 늘지 않는다 |
| 모델 동시 호출 | 인스턴스당 2건 | 한 건에 약 4초. 더 기다리게 하면 타임아웃만 난다 |

동시 20명이 같은 장애를 신고했을 때의 결과입니다(`eval/out/load.json`).

| | 고치기 전 | 고친 뒤 |
|---|---|---|
| 원인 정답 비율 | 60% | 100% |
| 완료 시간 중앙값 | 11.7초 | 1.4초 |
| 완료 시간 p95 | 15.7초 | 7.6초 |
| AI 설명이 붙은 비율 | 5% | 10% |

AI 설명은 10%에만 붙었습니다. 나머지는 규칙이 만든 설명이고, 원인과 조치는 같습니다. 더 많은 사람에게 AI 설명을 주려면 모델 서버를 늘려야 합니다.

## 감시
| 경고 | 조건 | 먼저 할 일 |
|---|---|---|
| `alert-app-5xx` | 5분 동안 5xx 5건 초과 | 최근 배포가 있었으면 롤백 기준을 확인한다 |
| `alert-app-restarts` | 5분 안에 재시작 2번 초과 | 로그에서 종료 사유를 본다. 메모리 부족이면 임베딩 모델 로딩을 의심한다 |
| `alert-store-connections` | 저장소 연결이 한도의 약 70% 초과 | 인스턴스 수와 풀 크기를 확인한다 |

매일 한 번 확인할 것: `/api/audit`의 결과가 정상인지, `gave_up` 상태로 끝난 사건이 20%를 넘지 않는지, 아웃박스에 8번 실패한 알림이 있는지.

## 장애가 났을 때
| 증상 | 원인 | 조치 |
|---|---|---|
| 화면에 "서버에 연결할 수 없습니다" | 앱이 꺼졌거나 `/readyz`가 503 | 저장소 접속을 먼저 확인한다. 저장소가 없으면 앱은 트래픽을 받지 않는다 |
| 모든 진단에 "언어 모델 응답 없음" | 모델 서버 정지 또는 서킷 브레이커 열림 | 원인과 조치는 그대로 쓸 수 있다. 모델 서버를 재시작하면 30초 안에 자동으로 다시 연결된다 |
| 진단이 "원인을 찾지 못했습니다"로만 끝남 | 점검 계정의 권한이나 카탈로그 주소가 틀림 | "확인하지 못한 항목"을 본다. 점검 실패 사유가 적혀 있다 |
| 승인했는데 "승인 권한이 없습니다" | 토큰이 틀렸거나 승인자 목록에 없음 | `TRIAGE_APPROVERS`에 이름과 해시를 추가하고 재시작한다 |
| 감사 로그의 해시 체인이 끊김 | 누군가 저장소의 행을 직접 수정 | 조치 승인을 멈추고, 외부로 보낸 알림의 해시와 비교해 바뀐 행을 찾는다 |
| 조치 도중 서버가 종료됨 | 배포나 재시작 | 사건이 `gave_up`으로 닫힌다. 조치 전 값은 감사 로그의 승인 기록과 카탈로그로 확인한다 |

## 백업과 복구
저장소는 Azure의 특정 시점 복원으로 되돌립니다. 사례 카드는 저장소에 있고 코드로도 관리하므로 `db/setup.py`로 언제든 다시 넣을 수 있습니다. 감사 로그를 복원하면 복원 시점 뒤의 기록이 사라집니다. 외부로 보낸 알림에 남은 번호와 비교해 빠진 구간을 기록합니다.

## 아직 확인하지 못한 것
- Azure에 실제로 배포했을 때의 콜드 스타트, 프라이빗 엔드포인트를 통한 시크릿 조회, 관리자 계정으로 역할을 만드는 권한
- 서버리스 GPU는 한국 중부에서 제공하지 않습니다. 모델을 CPU로 실행했을 때의 응답 시간은 Azure에서 측정하지 않았습니다.
- 모델 클라이언트는 Ollama의 `/api/chat` 형식만 지원합니다. Azure OpenAI를 쓰려면 연결 코드를 추가해야 합니다.
- 호출하는 쪽의 실제 설정은 실습 환경의 `wiring.json`에서 읽습니다. 실제 환경에서는 App Configuration이나 배포 도구에서 읽는 코드가 필요합니다. 없으면 카탈로그 값으로 점검하고, 설정을 되돌리는 조치는 제안하지 않습니다.
- CI를 GitHub에서 실행한 적은 없습니다. 구성 파일은 `ci/github-actions.yml`에 있고, `.github/workflows/ci.yml`로 옮기면 실행됩니다. 대신 같은 명령을 리눅스 컨테이너에서 실행해 단위, 화면, 수용 테스트와 이미지 취약점 검사가 통과했습니다([실행 결과](evidence/linux.txt)). `infra` 작업은 맥에서 `scripts/proof.py`로 실행했습니다.
