# 점심 협상 에이전트 (lunch-agents)

팀원마다 개인 AI 에이전트가 있고, 에이전트들이 원형 탁자에 둘러앉아 서로 설득하며 점심 식당을 정한다.
식당별 "예상 만족도"는 직접 학습한 모델이 계산하고, 이 모델은 MLOps 파이프라인(재학습 → 관문 → 승격 → 드리프트 감시)으로 계속 갱신된다.

![라운드마다 원형 탁자 장면으로 보여 주는 협상 화면](docs/images/negotiation.png)

## 무엇을 하나

1. **오늘의 취향 입력 (선택):** 버튼으로 종류·맛·양·피할 음식·걸을 거리를 고르거나, 한마디("어제 회식해서 해장하고 싶어요")를 쓴다. 한마디는 LLM이 같은 선택지로 바꿔 준다. 아무것도 안 해도 프로필로 참여한다.
2. **후보 선정 (코드):** 회사 근처 음식점(카카오 로컬 API, 576곳)에서 도보·알레르기·피할 음식·저녁 전용 가게를 거르고, 사람마다 가장 원하는 곳과 다 같이 무난한 곳으로 최대 9곳을 뽑는다.
3. **예상 만족도 (모델):** 사람 × 후보마다 1~5점을 계산한다. 직접 남긴 별점이 가장 크게 반영된다.
4. **협상 (LLM):** 에이전트가 라운드마다 제안·찬성·반대·절충·양보한다. 근거(메뉴, 양보 이력, 전체 순위)를 내면 코드가 사실인지 확인하고, 확인된 근거만 상대의 마음을 움직인다. 끝까지 갈리면 중재자가 정한다.
5. **결과와 피드백:** 1~3순위 식당을 보여 주고, 점심 후 별점(먹은 메뉴 포함)을 받는다. 별점은 다음 예측과 재학습에 쓰인다.

## 핵심 설계 판단

| 판단 | 이유 |
|---|---|
| **계산은 코드, 말은 LLM** | 거리·알레르기·점수·합의 판정은 결정론적인 코드가 한다. LLM은 발언, 한마디 해석, 근거 찾기만 맡아서 틀려도 결과가 망가지지 않는다 |
| **설득은 코드가 검증한다** | "그 집에 우동도 있어요" 같은 근거를 메뉴판·태그와 대조하고, 사실이면 듣는 사람의 허용 폭을 넓힌다. LLM이 말만 그럴듯하게 하는 협상을 막는다 |
| **예측 인터페이스 고정** | `predict(user_ids, restaurant_ids, context) -> {(user, restaurant): score}` 하나로 규칙 기반 → LightGBM → 원격 예측 서비스로 바꿔도 협상 코드는 그대로다 |
| **모든 예측을 버전·피처와 함께 기록** | predictions 테이블에 model_version과 그때 쓴 피처 값을 남긴다. 학습은 다시 계산하지 않고 기록값을 써서 예측 때와 학습 때 입력이 어긋나지 않는다 (training-serving skew 방지) |
| **새 모델은 shadow로 먼저** | 관문을 통과한 모델은 바로 바꾸지 않고 shadow로 같이 예측만 한다. 실제 별점이 쌓이면 champion보다 더 맞혔을 때만 승격한다 |
| **실제 데이터와 가상 데이터 분리** | 모든 데이터에 source(real/sim)를 남기고 모델도 `lunch-real`, `lunch-sim`으로 따로 둔다. 시뮬레이터는 파이프라인 검증용이고 실제 협상 모델은 real로만 학습한다 |
| **무료 LLM 한도 안에서** | NVIDIA Build 무료 엔드포인트(약 40 RPM)에 맞춰 속도 제한·지수 백오프를 넣고, 형식이 깨지면 최대 4회 재시도 뒤 규칙 발언으로 대체해 협상이 멈추지 않는다 |
| **별점은 비공개** | 에이전트는 내 지난 별점을 판단에 쓰지만 말하지 않는다 ("거기보다는 ○○는 어떨까요?"). 화면에도 예상 만족도는 내 것만 보인다 |

## 아키텍처

```mermaid
flowchart LR
  UI["ui<br/>Streamlit"] -->|협상 요청·진행 조회| API["api<br/>FastAPI"]
  API -->|작업| Q[("redis<br/>큐")]
  Q --> W["worker<br/>협상 엔진"]
  W -->|발언| LLM["LLM<br/>NVIDIA Build"]
  W -->|예상 만족도| P["predictor<br/>champion + shadow"]
  W --> DB[("postgres")]
  UI -->|취향·별점| DB
  S["scheduler<br/>Prefect 11:00·02:00"] -->|오늘 협상| Q
  S -->|감시 → 재학습 → 관문 → shadow| ML["mlflow"]
  ML --- M[("minio<br/>모델 파일")]
  ML --> P
  W -. 추적 .-> LF["langfuse"]
```

전부 `docker compose` 하나로 뜬다. 실시간 경로(화면 → API → 큐 → 워커)와 배치 경로(예약 → 감시 → 재학습 → 레지스트리)는 DB와 모델 레지스트리로만 연결된다.
구성요소별 설명과 협상 흐름은 [docs/architecture.md](docs/architecture.md)에 있다.

## MLOps 파이프라인

```mermaid
flowchart LR
  A[감시<br/>최근 20일 오차·분포] -->|드리프트| C
  B[새 별점 50건 이상] --> C[challenger 학습]
  C --> D{오프라인 관문<br/>MAE가 champion·규칙보다 낮나}
  D -->|통과| E{시스템 관문<br/>가상 팀으로 협상까지 돌려<br/>평균·최저 만족도 비교}
  E -->|통과| S[shadow 배포<br/>예측만 같이 하고 기록]
  S --> R{실제 별점 30건 이상<br/>champion보다 더 맞혔나}
  R -->|이김| F[champion 승격]
  F --> G[예측 서비스가<br/>재시작 없이 새 모델 사용]
  R -->|짐| X
  D -->|탈락| X[기존 모델 유지]
  E -->|탈락| X
```

- **학습:** LightGBM, 날짜순 80/20 분할, 피처는 학습·예측 공용 코드 하나(`ml/features.py`). 과거 기록 피처는 그 날짜 이전 데이터만 쓴다 (미래 정보 누수 방지)
- **레지스트리:** MLflow, champion·shadow 별칭. 관문·shadow 판정 결과는 모델 버전 태그에 JSON으로 남는다
- **피처 기록:** 예측할 때 쓴 피처를 점수와 함께 저장하고 학습은 그 값을 쓴다. 감시 단계가 기록값과 지금 다시 계산한 값의 차이(skew)를 잰다
- **서빙:** FastAPI가 champion·shadow 별칭을 30초마다 확인해 바뀌면 그 버전을 읽는다. shadow 점수는 응답에 따로 실려 기록만 된다
- **재학습:** Prefect flow, 매일 02:00(한국 시간) 예약 실행
- **감시:** 최근 20일 오차를 같은 모델의 앞 60일과 비교한다. 오차가 1.25배를 넘거나, 별점·잔차 분포가 바뀌고 오차도 늘면 재학습한다

![드리프트 주입 실험: 취향 변화 후 오차 상승 → 감지 → shadow 배포 → 실제 별점 비교 후 승격](docs/images/drift_experiment.png)

## 결과 (가상 팀 시뮬레이션 기준)

| 항목 | 결과 |
|---|---|
| 만족도 예측 오차 (MAE, 1~5점) | LightGBM **0.43** vs 규칙 기반 1.11 |
| 협상 결과 평균 만족도 | ML 예측으로 협상하면 3.54 → **4.35** |
| 재학습 승격 예 | challenger MAE 0.427 vs champion 0.523, 협상 시뮬레이션 평균 3.49 vs 3.41 → 승격 |
| 드리프트 주입 실험 | 취향 변화 후 오차 0.52 → 0.75, 다음 점검(4주)에서 감지 → shadow 배포 → 실제 별점 83건 비교(MAE 0.758 vs 0.789)로 승격. 다만 바뀌기 전 기록이 훨씬 많아 오차는 0.7 수준에 머문다 (최근 데이터 가중 학습이 다음 과제) |
| 피처 기록 | 가상 팀 학습 데이터의 100%를 예측 당시 기록값으로 학습. 예측 뒤 식당 태그를 고치면 감시가 skew를 잡아낸다 (테스트) |
| LLM 발언 안정성 | 재시도 2 → 4회로 규칙 발언 대체 33% → 13% (실제 LLM 협상 2회), 설득 근거 대상 실수는 근거만 버리고 발언 유지 |
| 테스트 | 115개 (mock LLM, 시나리오 회귀 테스트 포함). 실제 API 테스트는 `nvidia` marker로 분리 |

가상 팀원의 취향은 무작위라 우리 팀 입맛과 무관하다. 위 숫자는 파이프라인이 제대로 도는지에 대한 근거이고, 실제 팀 데이터로는 아직 검증하지 않았다.

## 기술 스택

| 영역 | 사용 |
|---|---|
| 언어·환경 | Python 3.13, uv |
| LLM | NVIDIA Build 무료 엔드포인트 (OpenAI 호환, `openai` SDK), mock provider |
| 화면 | Streamlit |
| ML | LightGBM, pandas |
| 실험·레지스트리 | MLflow |
| 예측 서비스 | FastAPI, uvicorn |
| 파이프라인 | Prefect (Docker 없이 Windows 호스트에서 실행) |
| 드리프트 감시 | Evidently |
| 저장소 | Postgres (앱·가상 팀·MLflow·Prefect·Langfuse, 테스트도), Alembic 마이그레이션, MinIO(S3 호환, 모델 파일) |
| 큐 | Redis + RQ (협상 워커) |
| LLM 추적 | Langfuse (self-hosted) |
| 배포 | Docker, docker compose |
| 외부 데이터 | 카카오 로컬 API (회사 근처 음식점) |
| CI | GitLab CI (`.gitlab-ci.yml`) |

## 빠른 시작

```bash
cp .env.example .env                                     # NVIDIA 키를 넣으면 실제 LLM, 없으면 mock
docker compose up -d --build                             # 화면 http://localhost:8501
LANGFUSE_ENABLED=true docker compose --profile langfuse up -d --build   # LLM 추적까지
```

각 화면 주소(API, MLflow, Prefect, Langfuse)와 운영 방법은 [docs/operations.md](docs/operations.md)에 있다.

Docker 없이 개발할 때:

```bash
uv sync
cp .env.example .env            # LLM_PROVIDER=mock 이면 키 없이 돈다
uv run python -m pytest -q      # mock LLM, Docker로 임시 Postgres를 띄워 전체 테스트

# 화면 (http://localhost:8501)
uv run --env-file .env streamlit run src/lunch/ui/app.py

# CLI
uv run --env-file .env lunch negotiate --users u_jihoon,u_sua,u_minho   # 협상 한 번
uv run lunch simulate --days 400                                       # 가상 팀 데이터 (lunch_sim 데이터베이스)
uv run lunch train --source sim                                        # 모델 학습·등록
uv run lunch pipeline run                                              # 감시 → 재학습 → 관문 → 승격
uv run lunch monitor experiment                                        # 드리프트 주입 실험
uv run lunch serve --source sim                                        # 예측 서비스 (http://127.0.0.1:8600/docs)
```

실제 LLM을 쓰려면 `.env`에 `LLM_PROVIDER=nvidia`, `NVIDIA_API_KEY`, `AGENT_MODEL`, `MEDIATOR_MODEL`을 넣는다.
회사 근처 음식점 가져오기, 자동 협상 예약, 각 화면(MLflow·Prefect) 띄우는 법은 [docs/operations.md](docs/operations.md)에 있다.

## 프로젝트 구조

```
src/lunch/
  negotiation/   협상 엔진: 후보 선정(engine), 에이전트 발언·검사(agents), 설득 검증(persuasion), 메시지 스키마(protocol)
  predictor/     예측: 규칙 기반, LightGBM(MLflow champion), shadow 비교, 원격 예측 서비스 호출
  ml/            학습·예측 공용 피처, 학습
  llm/           OpenAI 호환 클라이언트 하나, 속도 제한, mock, Langfuse 추적
  storage/       Postgres 연결·조회, Alembic 마이그레이션
  ui/            Streamlit 화면 (원형 탁자 장면, 대화, 입력)
  note.py        한마디 → 오늘의 취향 (LLM 해석)
  simulate.py    가상 팀 시뮬레이터
  api.py         앱 API (협상 등록·진행 상황), worker.py 협상 워커 (Redis 큐), schedule.py Prefect 예약
  service.py     예측 서비스 (FastAPI)
  pipeline.py    재학습 파이프라인 (Prefect)
  monitor.py     드리프트 감시·주입 실험 (Evidently)
prompts/         에이전트·중재자·한마디 해석 프롬프트 (코드에 하드코딩하지 않음)
tests/           단위 테스트, scenarios/ 시나리오 회귀 테스트
docs/            설계 문서
```

## 한계와 다음 단계

- **실사용 데이터 없음:** 모든 ML 숫자는 가상 팀 기준이다. 실제 팀 모델(`lunch-real`)은 별점이 쌓여야 학습된다
- **영업시간 없음:** "운영 중"은 카카오 목록에 있는지만 본다. 휴무일은 걸러지지 않는다
- **로그인 없음:** 이름만 고르면 들어가는 구조라 사내 네트워크 안에서만 쓴다. 외부 공개 전에 방문자별로 분리된 데모 모드가 필요하다
- **단일 호스트:** docker compose 한 대로 돈다. 워커는 늘릴 수 있지만, 여러 팀으로 확장하려면 팀 구분·인증과 RDS·S3 같은 관리형 서비스로 떼어내는 작업이 필요하다 (먼저 부하를 재고 막히는 곳만)

## 문서

| 문서 | 내용 |
|---|---|
| [docs/architecture.md](docs/architecture.md) | 구성요소, 협상 한 번의 흐름, 두 종류의 모델, MLOps 구성 |
| [docs/negotiation_protocol.md](docs/negotiation_protocol.md) | 라운드, 메시지 형식, 설득 규칙, 캐릭터, 양보 포인트 |
| [docs/data_schema.md](docs/data_schema.md) | 테이블 설계 |
| [docs/roadmap.md](docs/roadmap.md) | 0~8단계와 단계별 완료 기준·달성 결과 |
| [docs/scenarios.md](docs/scenarios.md) | 사용자 흐름, 시나리오 회귀 테스트 목록 |
| [docs/operations.md](docs/operations.md) | docker compose 운영 (띄우기, 화면 주소, 예약, 모델, LLM 추적, AWS) |
