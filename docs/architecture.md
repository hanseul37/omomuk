# 아키텍처

점심 협상(실시간)과 모델 재학습(밤)이 두 흐름으로 나뉘고, 둘은 Postgres와 MLflow 레지스트리로만 이어집니다.

- 만족도 모델·재학습: [ml.md](ml.md)
- LLM 호출·평가·발언 품질: [llm.md](llm.md)

## 한눈에 보기

![아키텍처](images/architecture.png)

원본은 `docs/diagrams/architecture.drawio`(draw.io)입니다. 아래는 모듈 단위 구성입니다.

```mermaid
flowchart TB
  subgraph RT["실시간 경로 (점심 한 번)"]
    UI["화면 · React<br/>web/ → nginx → /api"]
    API["앱 API · FastAPI<br/>api.py → worker.py (Redis 큐)"]
    NOTE["한마디 해석<br/>note.py"]
    NEG["협상 엔진<br/>negotiation/engine.py"]
    AG["에이전트 발언·검사<br/>negotiation/agents.py"]
    PER["설득 검증<br/>negotiation/persuasion.py"]
    LLM["LLM 클라이언트<br/>llm/client.py → NVIDIA Build / mock"]
    PRED["예측<br/>predictor/: 규칙 · LightGBM · 원격"]
  end
  subgraph BATCH["배치 경로 (사람과 무관)"]
    MON["드리프트 감시 · Evidently<br/>monitor.py"]
    PIPE["재학습 파이프라인 · Prefect<br/>pipeline.py"]
    TRAIN["학습 · LightGBM<br/>ml/train.py, ml/features.py"]
    SVC["예측 서비스 · FastAPI<br/>service.py"]
  end
  DB[("Postgres<br/>storage/")]
  REG[("MLflow<br/>실험·레지스트리")]

  UI --> API
  API --> NOTE --> LLM
  API --> NEG
  API --> DB
  NEG --> PRED
  NEG --> AG --> LLM
  AG --> PER
  NEG --> DB
  DB --> MON --> PIPE
  DB --> PIPE --> TRAIN --> REG
  REG --> SVC
  PRED -. LUNCH_PREDICTOR=remote .-> SVC
  PRED -. LUNCH_PREDICTOR=ml .-> REG
```

- 화면은 앱 API만 부릅니다. 화면 컨테이너에는 DB 주소도 비밀값도 없습니다.
- 실시간 경로와 배치 경로는 DB와 모델 레지스트리로만 이어집니다.
- 화면(`web/`, TypeScript)은 엔진 코드를 못 씁니다. 취향 질문·캐릭터 같은 규칙은 `GET /meta`로 받습니다.
- LLM 호출은 `llm/` 한 곳에서만 합니다.

## 여러 팀과 로그인

여러 회사의 팀이 한 서비스를 씁니다. 팀마다 근처 식당과 걷는 시간이 다르고, 협상·기록·별점은 팀 안에서만 보입니다.

```
카카오 로그인 ─┬─ 새 팀 만들기: 팀 이름·회사·주소 → 주소를 좌표로 → 워커가 반경 800m 식당을 카카오에서 가져옴
              └─ 초대 링크 /?join=<코드> → 이름만 넣고 새 프로필로 팀에 들어감 (이미 프로필이 있으면 로그인만으로 들어감)
```

| 주제 | 설계 |
|---|---|
| 로그인 (`auth.py`) | 카카오 OAuth로 회원 번호·닉네임만 받음. DB엔 `users.kakao_id`만. 세션은 서명한 쿠키(서버 저장소 없음). 돌아갈 곳은 화면 안 경로만, 콜백은 state 확인 |
| 초대 링크 | 팀 목록을 보여 주면 다른 회사 팀의 이름·위치가 드러나고 아무 팀에나 들어감 |
| API 권한 | 로그인한 사람의 팀으로 좁힘. 다른 팀 협상·기록 404, 다른 팀 사람 참여·남의 협상 별점 403. 프로필(알레르기, 대리인만 아는 메모)은 본인만(`/me/profile`), 팀원 목록엔 이름만. 취향·별점·메뉴 추가는 본인 이름으로만 |
| 식당 | `restaurants`(이름·분류·태그·메뉴판·휴무)는 공용, 겹치는 가게는 메뉴판도 공유. `team_restaurants`(걷는 시간·동네 목록 여부)는 팀별, 후보·규칙 점수·학습 피처가 씀 |
| 협상·알림 | 11:00 예약이 팀마다 큐에 넣고 끝날 때까지 지켜봄. "오늘 협상했나"·동시 실행 잠금은 팀·날짜 단위, 참여자는 같은 팀만. 결과는 팀 Teams 웹훅으로 (미등록 팀은 앱 안에서만, 기본 팀은 `LUNCH_NOTIFY_TEAM_URL`) |
| 팀 설정 | 웹훅은 서버가 호출하므로 `*.logic.azure.com`, `*.powerplatform.com`, `*.webhook.office.com`(예전 커넥터)만 받고 다시 내보내지 않음. 나가도 지난 별점은 학습에 남음. 나머지: [운영](operations.md#팀-만들기와-초대) |
| 모델은 하나 | 모든 팀 별점으로 하나를 학습해 공통 규칙("샐러드 평균이 높고 오늘 가볍게를 고른 사람은 포케집에 높게 준다")을 배움. 사람별 차이는 과거 별점 피처가 냄. 팀별 학습은 별점 수백 건뿐이라 새 팀이 첫날 덕을 못 봄 |

## 배포 (docker compose)

컨테이너: [운영: 구성](operations.md#2-구성), 예약: [운영: 예약 실행](operations.md#5-예약-실행-prefect)

- 밖에 여는 포트는 `web`(8501) 하나입니다. nginx가 화면 파일을 내보내고 `/api/`를 앱 API로 넘깁니다.
- `api`: `POST /negotiations` → Redis 큐, `GET /jobs/{id}`, SSE `/negotiations/{id}/events`(발언을 받는 대로 말풍선).
- `worker`(RQ): 협상 id가 생기면 바로 작업 정보에 적어 API가 따라옵니다. 화면을 닫아도 협상은 끝까지 돕니다. `running`으로 1시간 넘게 멈춘 협상(워커가 죽음)은 다음 작업이 `failed`로 정리합니다.
- `mlflow`: 메타데이터는 Postgres, 모델 파일은 MinIO. `--serve-artifacts`라 클라이언트에 S3 키가 필요 없습니다.
- `redis`: 협상 큐, 모든 프로세스가 공유하는 LLM 속도 제한, Langfuse 큐. `minio` 버킷: `mlflow`, `langfuse`, `backups`

## 구성요소

| 구성요소 | 위치 | 하는 일 |
|---|---|---|
| 화면 | `web/` | 로그인·팀 만들기·초대, 취향·한마디·별점 입력, 라운드 장면·식권, 실시간 중계 |
| 로그인·팀 | `auth.py`, `teams.py` | 세션 쿠키 서명, 팀 만들기(주소 → 좌표 → 근처 식당), 초대 코드, 팀별 식당 동기화 |
| 앱 API | `api.py`, `worker.py` | DB 읽기·쓰기, 협상을 Redis 큐에 넣고 워커가 실행 |
| 한마디 해석 | `note.py`, `prompts/note.md` | LLM이 자유 입력을 취향 선택지(JSON)로. 선택지 밖 값은 거부, 버튼 값이 우선 |
| 협상 엔진 | `negotiation/engine.py` | 후보 거르기·뽑기, 라운드, 합의 판정, 양보 포인트, 2·3순위 |
| 에이전트 | `negotiation/agents.py`, `prompts/agent.md` | 발언 1개(JSON) 생성과 검사(형식, 존댓말, 비공개, 근거 사실 여부). 실패하면 규칙 발언 |
| 설득 검증 | `negotiation/persuasion.py` | 근거를 메뉴·양보 이력·전체 순위와 대조, 듣는 사람의 허용 폭 계산. 차례마다 입장(`stance`: 절충안으로 옮김 > 선두를 받아들임 > 자유 발언)을 한 번 정해 지시문·규칙 발언·검사·기록이 같이 씀 |
| 중재자 | `negotiation/mediator.py`, `prompts/mediator.md` | 판정은 코드, 이유만 LLM |
| LLM 클라이언트 | `llm/` | OpenAI 호환 호출, Redis 공유 속도 제한, 429/5xx 백오프, 형식 오류 4회 재시도, Langfuse 추적 |
| 예측 | `predictor/`, `service.py` | `{(user, restaurant): score}` (1~5). 서비스는 `POST /predict` → 점수 + model_version |
| 학습·레지스트리 | `ml/`, `ml/registry.py` | 피처, LightGBM 학습, MLflow 등록. 별칭·버전 태그·이름, 승격·롤백·드리프트 표시, 함수마다 MLflow 주소 설정 |
| 재학습·감시 | `pipeline.py`, `monitor.py` | 감시 → 학습 → 관문 → 승격, 롤백(`lunch model rollback`). 운영 협상의 규칙 대체율·API 실패율 |
| 알림 | `notify.py` | Teams Adaptive Card (팀용·운영용 주소 따로) |
| 팀 기록 | `stats.py` | 이달의 배지(양보왕·설득왕·고집왕·소원성취·귓속말러, 대화에서 이름 밑 칭호), 자주 간 곳, 정한 방식, 주별 팀 별점, 금요일 명대사(LLM, `weekly_quotes`). `GET /team/stats` |
| 백업·정리 | `backup.py`, `cleanup.py` | pg_dump → MinIO, 오래된 백업·리포트·임시 DB 삭제 |
| 시뮬레이터 | `simulate.py` | 가상 팀 협상·별점 (LLM 0회) |

## 에이전트란

에이전트는 따로 도는 프로그램이 아니라 **프로필 데이터 + 그 프로필을 넣은 프롬프트**입니다. 엔진이 차례마다 그 프롬프트로 LLM을 부릅니다.

캐릭터가 말투·중요하게 보는 것·양보 성향을 정합니다. 기본값은 프로필에 있고, 오늘의 취향에서 그날만 바꿉니다.

| 양보 성향 | 캐릭터 |
|---|---|
| 잘 양보함 | 분위기메이커, 츤데레 |
| 적당히 맞춤 | 실속파, 건강파, 모험가 |
| 잘 안 물러섬 | 미식가 |

## 협상 한 번의 흐름

```mermaid
sequenceDiagram
  participant U as 화면
  participant E as 협상 엔진
  participant P as 예측
  participant A as 에이전트 (사람마다)
  participant L as LLM
  participant D as DB
  U->>E: 참여자, 오늘의 취향
  E->>E: 후보 거르기 (도보·정기 휴무·알레르기·피할 음식·저녁 전용)
  E->>P: 참여자 × 후보 예상 만족도
  P-->>E: 점수 (model_version과 함께 predictions에 기록)
  E->>E: 추천 점수 = 예상 만족도 − 최근 실제 방문 감점
  E->>E: 후보 최대 9곳 (사람별 1위(3명 이하면 1·2위) + 그룹 점수, 분류당 2곳, 새로운 곳 한 자리)
  loop 1라운드: 각자 제안
    E->>A: 후보·내 점수·대화 기록
    A->>L: 프롬프트
    L-->>A: 발언 JSON
    A->>A: 검사 (실패하면 재시도, 끝내 실패하면 규칙 발언)
    A-->>E: 발언
  end
  E->>E: 압축 후보 (제안 상위 2곳 + 그룹 1위)
  loop 2~6라운드
    U-->>D: (선택) 내 에이전트에게 귓속말 (글은 1라운드부터, 버튼은 2라운드부터)
    E->>D: 차례마다 안 읽은 귓속말 확인
    E->>A: 지난 라운드 근거로 설득됐는지 (코드 계산, 귓속말 버튼이 있으면 그대로)
    A->>L: 프롬프트 (설득됐으면 찬성·양보해야 함)
    L-->>A: 발언 + 근거
    A-->>E: 근거가 사실인지 확인된 발언
    E->>E: 모두 같은 곳이면 합의
  end
  E->>E: 끝까지 갈리면 중재자 판정
  E->>D: 발언·결과·양보 포인트·2·3순위
  E-->>U: 라운드마다 원형 탁자 장면
  U->>D: 점심 후 별점·먹은 메뉴
```

설득 규칙: [negotiation_protocol.md](negotiation_protocol.md#설득-negotiationpersuasionpy), 귓속말: [negotiation_protocol.md](negotiation_protocol.md#귓속말-사람이-협상에-끼어들기)

## 저장소

- **Postgres 하나**에 용도별 데이터베이스: `lunch`(운영), `lunch_sim`(가상 팀), `lunch_gate_*`(재학습 관문, 쓰고 지움), `mlflow`, `prefect`, `langfuse`
- 앱 DB(`lunch`)와 `mlflow`는 매일 MinIO `backups`에 백업합니다. 앱 DB는 올리기 전 임시 DB에 되살려 행 수를 확인하고, 14일치를 남깁니다.
- 테스트도 Postgres에서, 테스트마다 템플릿을 복사한 새 데이터베이스로 돕니다.
- `storage/pg.py`가 `?` 자리표시, `row["col"]`·`row[0]`, `with conn:`(트랜잭션)을 맞춰 줍니다. 날짜 계산은 파이썬(`ts()`)에서 합니다.
- 스키마 원본은 Alembic 마이그레이션(`storage/migrations`)뿐이고 `migrate` 컨테이너가 적용합니다. 테이블 설계: [data_schema.md](data_schema.md)
- 모든 행에 source(real | sim)가 남고, 모든 예측은 model_version·피처·역할(serve | shadow)과 함께 predictions에 남습니다.
