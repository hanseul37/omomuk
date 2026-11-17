# 운영 (docker compose)

전체 스택을 `docker compose` 하나로 띄웁니다. 같은 파일을 AWS EC2 같은 리눅스 서버에 그대로 올려도 됩니다.

## 0. 준비
1. Docker Desktop(Windows·macOS) 또는 Docker Engine(리눅스)
2. 저장소 루트에 `.env` 파일을 만들고 비밀값을 넣습니다. compose가 읽기 때문에 비어 있어도 파일은 있어야 합니다. 커밋하지 마세요.
   - LLM: `LLM_PROVIDER=nvidia`, `NVIDIA_API_KEY`, `AGENT_MODEL`, `MEDIATOR_MODEL` (없으면 mock 발언)
   - 카카오 (식당 가져오기·로그인 공용): `KAKAO_REST_API_KEY`, 선택 `KAKAO_CLIENT_SECRET`. 기본 팀 위치: `COMPANY_ADDRESS`
   - 로그인 세션: `SESSION_SECRET` (긴 무작위 문자열, 예: `python -c "import secrets; print(secrets.token_hex(32))"`). 없으면 API를 다시 띄울 때마다 모두 로그아웃됩니다
   - 화면 주소: `LUNCH_UI_URL` (카카오 로그인 Redirect URI와 알림 링크. 기본 `http://localhost:8501`)
   - 알림(Teams): `LUNCH_NOTIFY_TEAM_URL`(기본 팀 협상 결과, 다른 팀은 팀 설정에서 등록), `LUNCH_NOTIFY_OPS_URL`(실패·이상), `LUNCH_UI_URL`(알림의 화면 링크, 선택). 없으면 로그만 남깁니다. 만드는 법은 [11. 알림](#11-알림-teams)
3. 외부 서버에 올릴 때는 `docker-compose.yml`의 `# CHANGEME` 비밀번호를 `.env` 값으로 바꿉니다.
   (`POSTGRES_PASSWORD`, `REDIS_AUTH`, `MINIO_ROOT_PASSWORD`, `LANGFUSE_*`)

## 1. 띄우기·끄기
```
docker compose up -d --build                                       # 앱 스택
LANGFUSE_ENABLED=true docker compose --profile langfuse up -d --build  # LLM 추적(Langfuse)까지
docker compose ps                                                  # 상태
docker compose logs -f worker                                      # 협상 워커 로그
docker compose down                                                # 끄기 (데이터는 볼륨에 남음)
```
PowerShell에서는 `$env:LANGFUSE_ENABLED="true"; docker compose --profile langfuse up -d --build`로 띄웁니다.
Langfuse 묶음(약 2.4GB)은 `docker compose stop`으로 꺼지지 않습니다. `docker compose --profile langfuse stop langfuse-web langfuse-worker clickhouse`로 따로 끕니다.

이 PC는 `C:\Users\hanse\.wslconfig`로 Docker(WSL)를 메모리 10GB, 8스레드까지만 쓰게 묶어 두었습니다. 바꾸면 `docker compose stop` → `wsl --shutdown` → Docker Desktop 다시 시작 → `docker compose up -d`.

| 화면 | 주소 |
|---|---|
| 점심 협상 | http://localhost:8501 (팀원: `http://<이 PC IP>:8501`) |
| API 문서 | http://localhost:8700/docs |
| MLflow (실험·모델 레지스트리) | http://localhost:5050 |
| Prefect (예약·재학습 실행 기록) | http://localhost:4200 |
| Langfuse (LLM 추적·평가) | http://localhost:3000 (`admin@lunch.local` / `lunch-admin`) |
| MinIO 콘솔 (모델 파일) | http://localhost:9001 (`minio` / `lunch-minio`) |

화면(8501)만 다른 PC에서 열 수 있고, 나머지 주소는 이 PC에서만 열립니다. API에는 인증이 없어서, 화면의 nginx가 docker 내부망(`api:8700`)으로 넘겨 줍니다.

## 2. 구성

| 컨테이너 | 하는 일 |
|---|---|
| `web` | 화면 (React, nginx). DB 없이 `/api/`로 앱 API만 부름. `.env`를 받지 않음 |
| `api` | 화면이 쓰는 모든 읽기·쓰기, 협상 등록(큐), 상태·발언 조회, SSE |
| `worker` | 큐에서 협상을 꺼내 실행 (`docker compose up -d --scale worker=2`로 늘림. 여럿이어도 그날 실제 협상은 날짜 잠금으로 하나만) |
| `predictor` | 예상 만족도 (MLflow champion·shadow 모델, 없으면 규칙 기반) |
| `scheduler` | Prefect 예약: 평일 11:00 오늘 협상, 매일 02:00 재학습 (한국 시간) |
| `mlflow` | 실험·레지스트리 서버. 메타데이터는 Postgres, 모델 파일은 MinIO |
| `prefect-server` | 예약·파이프라인 실행 기록 |
| `migrate` | Postgres 스키마를 Alembic으로 최신화하고 종료 |
| `postgres` | DB: `lunch`(앱), `mlflow`, `prefect`, `langfuse` |
| `redis` | 협상 큐(db 1), Langfuse 큐 |
| `minio` | S3 호환 저장소: `mlflow` 버킷(모델 파일), `langfuse` 버킷(추적 이벤트) |
| `langfuse-web`, `langfuse-worker`, `clickhouse` | LLM 추적 (profile `langfuse`) |

데이터는 볼륨 `pgdata`, `redisdata`, `miniodata`, `clickhousedata`, `reports`(감시 리포트)에 남습니다.
완전히 지우려면 `docker compose down -v`를 실행합니다. **되돌릴 수 없습니다.**

## 3. 스키마 변경 (Alembic)
- Postgres 스키마는 Alembic이 관리합니다. `migrate` 컨테이너가 뜰 때마다 `lunch db upgrade`를 한 번 실행하고 끝나며, 다른 앱 컨테이너는 그다음에 뜹니다.
- 스키마의 원본은 `server/storage/migrations/versions/`뿐입니다. 기준선 0001은 고치지 않습니다.
- 스키마를 바꾸는 순서
  1. `uv run lunch db revision -m "설명"`으로 파일을 만들고, `upgrade()`·`downgrade()`에 SQL을 씁니다 (`op.execute`, `op.add_column` 등).
  2. `docs/data_schema.md`를 고칩니다.
  3. 테스트를 돌립니다. 템플릿 DB가 모든 마이그레이션으로 만들어지고, `tests/test_storage.py`가 내렸다 올리기를 확인합니다.
  4. `docker compose up -d --build`를 실행하면 migrate가 새 버전을 적용합니다.
- 지금 버전 확인: `docker compose run --rm migrate lunch db current`

### 백업과 복원
- 바로 백업: `docker compose exec scheduler lunch db backup`
- 백업 목록은 MinIO 콘솔(http://localhost:9001) → `backups` 버킷. 파일 이름은 `{DB}/{UTC 시각}.dump`입니다.
- 되살리기 (앱을 멈추고, 받은 파일이 `lunch.dump`일 때)
  ```
  docker compose stop ui api worker scheduler predictor
  docker compose cp lunch.dump postgres:/tmp/lunch.dump
  docker compose exec postgres pg_restore -U lunch -d lunch --clean --if-exists --no-owner /tmp/lunch.dump
  docker compose up -d
  ```

## 4. 처음 한 번
### 카카오 로그인 켜기
식당 검색에 쓰는 같은 카카오 앱(developers.kakao.com → 내 애플리케이션)에서 합니다. 왼쪽 **≡ 메뉴**로 아래 화면을 엽니다.
1. **제품 설정 → 카카오 로그인 → 일반**: 사용 설정 상태 **ON** (OFF면 로그인 때 `KOE004`)
2. **앱 설정 → 앱 → 플랫폼 키 → REST API 키** (`.env`의 `KAKAO_REST_API_KEY`와 같은 키)
   - **카카오 로그인 리다이렉트 URI**에 `http://localhost:8501/api/auth/kakao/callback` → [저장]. 글자가 하나라도 다르면 `KOE006`.
     다른 주소로 열면 `LUNCH_UI_URL`과 같은 주소로 등록합니다 (예: `http://<이 PC IP>:8501/api/auth/kakao/callback`).
   - **클라이언트 시크릿**: REST API 키는 기본으로 켜져 있어 꼭 필요합니다. 코드를 `.env`의 `KAKAO_CLIENT_SECRET`에 넣습니다.
3. **제품 설정 → 카카오 로그인 → 동의항목**: 닉네임 [설정] → 필수 동의. 다른 항목은 켜지 않습니다.
4. `.env`에 `SESSION_SECRET`을 넣고 `docker compose up -d`

서버에서 로그인하는 방식(REST API)이라 Web 플랫폼·JavaScript 키 설정은 필요 없습니다.

### 팀 만들기와 초대
- 처음 들어온 사람은 카카오로 로그인한 뒤 **새 팀 만들기**에서 팀 이름·회사 이름·회사 주소·내 이름을 넣습니다.
  주소로 회사 위치를 찾고, 워커가 반경 800m 안 음식점을 카카오에서 가져옵니다(수십 초). 끝나면 "내 프로필"에서 못 먹는 것·좋아하는 음식을 채웁니다.
- 위쪽 **팀 설정**에서 팀 이름·회사·주소를 고치고, 초대 링크를 새로 만들고(링크가 밖으로 샜을 때), 팀 Teams 알림 웹훅을 등록합니다.
  주소를 바꾸면 새 주소 근처 식당을 다시 가져오고 예전 동네 식당은 목록에서 뺍니다.
- **팀 설정 → 팀원**에서 팀원을 내보내고(팀원 누구나), **팀 나가기**로 내가 나갑니다. 나간 사람의 지난 기록은 팀에 남고, 그 카카오 계정은 다른 팀을 만들거나 들어갈 수 있습니다.
- 위쪽 **팀원 초대**를 누르면 초대 링크(`/?join=<코드>`)가 복사됩니다. 링크로 들어온 사람은 로그인 뒤 이름만 넣고 바로 팀에 들어갑니다.
- 이미 팀에 내 프로필이 있으면 로그인만 하면 바로 들어갑니다. 없으면 초대 링크에서 이름을 넣어 새로 만듭니다.
  여러 팀 이전부터 있던 기본 팀(`t_default`)의 프로필(지훈·수아 등 데모 팀원)은 카카오와 연결되지 않은 채로 남고, 초대 링크로 가져갈 수 없습니다.
  기본 팀 초대 코드: `docker compose exec postgres psql -U lunch -d lunch -tAc "SELECT invite_code FROM teams WHERE id = 't_default'"`
- 식당은 매주 월요일 06:00 동기화가 팀마다 카카오와 맞춥니다. 바로 맞추려면 팀 설정에서 주소를 다시 저장하거나,
  기본 팀은 `docker compose run --rm api lunch import-restaurants`(`.env`의 `COMPANY_ADDRESS` 기준)를 실행합니다.
  바뀐 내용은 `restaurant_changes` 테이블에 팀별로 남습니다. 새로 들어온 가게의 알레르기 관련 태그는 꼭 직접 확인하세요.

## 5. 예약 실행 (Prefect)

| 시각 (한국) | 언제 | 작업 | 하는 일 |
|---|---|---|---|
| 02:00 | 매일 | `lunch-retrain` | shadow 판정, 드리프트 감시, 필요하면 재학습 |
| 03:00 | 매일 | `db-backup` | DB 백업, 복원 확인 |
| 05:00 | 일요일 | `cleanup` | 오래된 리포트·임시 DB 정리 |
| 06:00 | 월요일 | `restaurants-sync` | 카카오 식당 목록과 맞추기 |
| 09:00 | 매일 | `schedule-check` | 예약이 살아 있는지 확인 |
| 11:00 | 평일 | `lunch-today` | 팀마다 협상 (시작·끝 알림) |
| 14:00 | 금요일 | `weekly-quote` | 이번 주 명대사 고르기 |

- **평일 11:00 `lunch-today`**: 팀마다 그날 참여자로 협상을 큐에 넣고 끝날 때까지 지켜봅니다. 2분 안에 아무 워커도 꺼내지 않거나(워커가 죽음) 20분 안에 끝나지 않으면 예약을 실패로 남겨 운영 알림이 갑니다.
  프로필이 있으면 입력하지 않아도 모두 참여하고('오늘 빠져요'만 제외), 2명 이상일 때 하루 한 번만 돕니다.
- **매일 02:00 `lunch-retrain`(real)**: shadow 판정 → 드리프트(취향이 바뀌어 오차가 커졌나)·skew(피처 계산이 어긋났나) 감시 → 새 별점 50건 이상이거나 드리프트면 재학습(Optuna로 설정 30가지를 시험해 고름, `server/schedule.py`의 `TUNE_TRIALS`) → 관문 → shadow 배포
- **매일 03:00 `db-backup`**: `lunch`·`mlflow`(데모 모드면 `lunch_demo`도) 데이터베이스를 `pg_dump`로 떠서 MinIO `backups` 버킷에 올립니다. 올리기 전에 앱 DB 백업을 임시 DB(`lunch_restore_check`)에 되살려 표마다 행 수가 같은지 확인하고, 14일 지난 백업은 지웁니다. 실패하면 운영 알림.
- **매일 09:00 `schedule-check`**: 예약마다 앞으로 잡힌 실행이 있는지 봅니다. 예약이 활성이어도 스케줄러가 조용히 실패하면 실행이 안 생기기 때문입니다. 없으면 운영 알림.
- **금요일 14:00 `weekly-quote`**: 팀마다 그 주 실제 협상 발언 중 명대사 하나를 LLM으로 골라 `weekly_quotes`에 둡니다(팀 기록 화면). 규칙 발언은 빼고, 발언이 없는 팀은 건너뜁니다. 바로 고르려면 `docker compose exec scheduler lunch quote`.
- **일요일 05:00 `cleanup`**: 30일 지난 드리프트 리포트(`data/reports/drift-*.html`)와, 작업이 중간에 죽어 남은 임시 데이터베이스(`lunch_gate_*`, `lunch_restore_check`)를 지웁니다. 협상·예측·별점 행은 하루 수십 행이라 지우지 않습니다. 재학습과 드리프트 감시가 전 기록을 씁니다.
- **월요일 06:00 `restaurants-sync`**: 팀마다 회사 근처 음식점을 카카오에서 다시 가져와 DB와 맞춥니다(추가·문 닫음·다시 엶·변경). 한 팀에서 한 번에 10% 넘게 사라지면 그 팀은 반영하지 않고 실패로 남습니다(다른 팀은 계속). `.env`의 `KAKAO_REST_API_KEY`가 필요하고, 기본 팀은 `COMPANY_ADDRESS`를 씁니다.
- Prefect 화면의 Deployments에서 다음 실행 시각을 보고, "Run"으로 바로 실행할 수 있습니다.
- 시각을 바꾸려면 `server/schedule.py`의 cron을 고치고 `docker compose up -d --build scheduler`를 실행합니다.

## 6. 모델
champion(지금 쓰는 모델)·shadow(점수만 옆에 적어 두는 시험 중인 모델)·관문의 뜻과 교체 과정은 [아키텍처: MLOps 구성](architecture.md#mlops-구성)에 예시와 함께 있습니다.
- 실제 협상 모델은 `lunch-real`입니다. 별점이 쌓이기 전에는 규칙 기반으로 돕니다.
- 가상 팀으로 파이프라인 시험: `docker compose run --rm api sh -c "lunch simulate --days 400 && lunch pipeline run"`
  (가상 팀은 `lunch_sim` 데이터베이스를 쓰고, 관문용 임시 데이터베이스는 쓰고 지웁니다)
- champion·shadow 별칭은 MLflow 화면 → Models → `lunch-real` / `lunch-sim`에서 봅니다. 관문·shadow 판정 결과는 버전 태그 `gate`, `shadow_review`에 있습니다.
- 예측 서비스는 별칭을 30초마다 확인해서, 재시작 없이 새 모델로 바꿉니다.
- 손으로 학습할 때 설정 튜닝: `docker compose run --rm api lunch train --db lunch_demo --source real --tune 30`. 출력에 기본 설정과 고른 설정의 검증 오차, 고른 설정값이 나옵니다. `--tune`이 없으면 기본 설정(`PARAMS`)으로 학습합니다.
- 모델 버전마다 학습 데이터의 지문이 남습니다. MLflow 실행의 **Datasets**에 학습·평가 데이터(행 수, 스키마, 지문)가, 모델 버전 태그 `train_data`에 지문과 날짜 범위가 있습니다. 두 버전의 지문이 같으면 같은 데이터로 학습한 것입니다.
- 새 champion이 이상하면 되돌립니다: `docker compose exec api lunch model rollback` (직전 champion으로, `--to 3`처럼 버전 지정도 가능). 승격할 때 직전 champion을 버전 태그 `previous_champion`에 남기고, 내린 버전에는 `rolled_back` 태그가 붙습니다. 운영 알림도 갑니다.

### 데모 DB와 운영 전환
실제 별점이 쌓이기 전에도 LightGBM 추천을 보려면, 지금 팀원·식당으로 가상 협상·별점을 채운 데모 DB를 씁니다.
- 만들기: `docker compose run --rm api lunch demo` → `lunch_demo` 데이터베이스에 약 6개월 치(평일 130일)를 채우고 바로 학습합니다. 팀원과 프로필은 `lunch` DB에서 가져오고, 숨은 취향은 프로필에서 출발해 노이즈를 섞습니다.
- 앱이 데모 DB를 보게 하기: `.env`에 `LUNCH_DB=lunch_demo`를 넣고 `docker compose up -d`.
- 모델 이름은 앱이 보는 DB를 따릅니다. `lunch` → `lunch-real`, `lunch_demo` → `lunch-real-demo`. 매일 재학습·드리프트 감시도 데모 DB와 데모 모델로 돕니다.
- **운영 시작**: `.env`에서 `LUNCH_DB`를 지우거나 `lunch`로 바꾸고 `docker compose up -d`. 빈 `lunch` DB와 `lunch-real` 모델을 쓰므로 데모 데이터와 데모 모델은 전혀 쓰이지 않고, 별점이 쌓일 때까지 규칙 기반으로 추천합니다.

## 7. LLM 추적 (Langfuse)
- `LANGFUSE_ENABLED=true`로 띄우면 실제 LLM 협상 하나가 trace 하나로 남습니다.
  - 구조: 협상 → 발언 차례(span) → LLM 시도(generation)
  - 다시 쓰게 한 시도는 걸린 검사와 함께 WARNING, 규칙 발언으로 대체된 차례는 ERROR로 표시됩니다.
- mock 협상(가상 팀 시뮬레이션)은 남기지 않습니다.
- 프롬프트에 팀원 취향·비공개 메모가 들어가므로, 직접 띄운 로컬 Langfuse에만 보냅니다.

### 운영 LLM 품질
- 발언마다 LLM 시도 횟수와 규칙 발언 대체 이유(`messages.attempts`, `fallback`)를 남깁니다. 평가(`lunch eval`)와 같은 지표를 실제 협상으로 봅니다.
- 협상이 끝날 때 그 협상의 규칙 대체율이 15%, API 실패율이 10%를 넘으면 운영 알림이 갑니다. 평가 기준값의 대체율은 1% 안팎이라, 넘으면 모델이 바뀌었거나 프롬프트가 깨졌다는 뜻입니다.
- 최근 품질: `docker compose exec api lunch monitor llm --days 7`. 규칙 발언으로 대체된 차례가 마지막에 어떤 위반 종류에 걸렸는지도 보여 줍니다.

## 8. LLM 평가 (`lunch eval`)
프롬프트·모델·에이전트 코드를 바꿨을 때 나아졌는지 숫자로 비교하고, 나빠졌으면 막습니다.

- **케이스**: `evals/cases.json` 12개
  - 취향이 갈리는 3명·5명, 해산물 알레르기, 마라 호불호, 별점 낮은 곳, 비공개 메모, 한마디만 입력,
    미식가끼리, 같은 취향, 연속 양보, 도보 제한, 캐릭터 섞임
- LLM 요청 속도 제한(`LLM_MAX_RPM`, 기본 분당 35회)은 Redis 하나로 워커·API·평가가 함께 셉니다. 평가와 협상을 동시에 돌려도 합쳐서 한도를 넘지 않습니다 (Redis에 닿지 않으면 프로세스마다 따로 셈).
- 케이스마다 `lunch_eval` 데이터베이스를 새로 만들고 날짜·예측기(규칙 기반)를 고정합니다. LLM 말고는 매번 조건이 같습니다.
- **실행** (compose가 떠 있을 때, 실제 LLM 사용):
  ```
  uv run --env-file .env lunch eval                    # 한 번씩, 약 10분
  uv run --env-file .env lunch eval --runs 2 --gate    # 두 번씩 평균, 기준값보다 나빠지면 실패
  uv run --env-file .env lunch eval --cases five_split,seafood_allergy   # 일부만
  ```
  Langfuse에도 남기려면 `LANGFUSE_ENABLED=true LANGFUSE_HOST=http://127.0.0.1:3000 LANGFUSE_PUBLIC_KEY=pk-lf-lunch-local LANGFUSE_SECRET_KEY=sk-lf-lunch-local`을 붙입니다.
- **지표**
  - 규칙 대체율, 첫 시도 통과율, 위반 종류별 수 (검사가 붙인 이름표로 셈)
  - 안전: 하드 제약·비공개·별점 노출 (0이어야 함)
  - 결과의 그룹·최저 예상 만족도, 라운드 수, 설득 근거 비율
  - LLM 호출·토큰·시간
  - LLM 심사위원 점수: 존댓말·논리·캐릭터·다양성 (1~5)
- **결과**: `evals/results/<프롬프트 버전>.json`, MLflow `lunch-llm-eval`, Langfuse 데이터셋 `lunch-eval`(Datasets에서 실행끼리 비교)
- **관문**(`--gate`): `evals/baseline.json`과 비교해 아래 중 하나라도 해당하면 실패합니다.
  - 안전 위반이 1건이라도 있음
  - 규칙 대체율 +5%p 초과, 그룹 만족도 -0.1 초과, 심사 점수 -0.3 초과
- 프롬프트를 고쳐서 나아졌으면 `--save-baseline`으로 기준값을 갱신하고 함께 커밋합니다.
- **판정 불가**(종료 코드 3): API 한도·장애로 발언 차례의 10% 넘게 규칙 발언이 대신 나갔거나(`api_error_rate`), `--timeout`(초)을 넘겨 케이스를 다 못 돌면 관문을 판정하지 않고 기준값도 갱신하지 않습니다. 프롬프트 탓이 아니라 API 사정이라 실패(종료 코드 1)와 구분합니다.
- **언제 돌리나**: 프롬프트·에이전트·LLM·협상 코드를 바꾸면 개발 PC에서 `lunch eval --runs 2 --gate`를 돌리고 결과를 확인한 뒤 커밋합니다. 24회에 약 70분 걸립니다.
- **CI**: 자동으로는 돌지 않고 GitLab 파이프라인 화면의 수동 실행 버튼(`llm-eval`)으로만 돕니다. 한 번에 1시간 넘게 걸려 GitLab 무료 CI 시간(월 400분)을 금방 쓰기 때문입니다.
  버튼은 GitLab CI 변수 `NVIDIA_API_KEY`, `AGENT_MODEL`, `MEDIATOR_MODEL`이 있을 때 생기고, 작업은 2시간이면 끊깁니다. 판정 불가는 경고로만 남습니다.

## 9. 로컬 개발 (Docker 없이)
- DB는 Postgres 하나입니다. `DATABASE_URL`이 없으면 compose의 postgres(`127.0.0.1:5432`, `lunch` DB)에 붙습니다.
  - `lunch simulate`·`lunch train`·`lunch pipeline`의 `--db`에는 데이터베이스 이름(기본 `lunch_sim`)이나 주소를 넣습니다.
  - 시뮬레이션은 그 데이터베이스를 지우고 새로 만듭니다. 운영 `lunch`는 지울 수 없게 막아 두었습니다.
- 화면 테스트: `cd web && npm test` (단위), `npm run e2e` (끝-끝: 운영과 따로 뜨는 테스트 스택 127.0.0.1:8601에 실제 브라우저로, 먼저 `docker compose build api web`).
- 테스트: `uv run python -m pytest -q` (mock LLM). Docker로 임시 Postgres를 띄우고 테스트마다 새 데이터베이스를 씁니다.
  CI처럼 서버가 이미 있으면 `TEST_DATABASE_URL`을, 실제 Redis 큐 테스트에는 `TEST_REDIS_URL`을 지정합니다.
- 화면 띄우기: 화면은 API만 부르므로 API와 워커를 먼저 띄웁니다. 카카오 앱 없이 시험하려면 `AUTH_DEV=1`로 API를 띄우면 로그인 화면에 개발용 로그인이 나옵니다 (운영에서는 켜지 않습니다).
  ```
  uv run --env-file .env lunch api        # http://localhost:8700
  uv run --env-file .env lunch worker     # 협상 실행 (Redis 필요)
  cd web && npm install && npm run dev    # http://localhost:5173, /api는 127.0.0.1:8700으로
  ```
- MLflow는 `MLFLOW_TRACKING_URI`가 없으면 compose의 http://localhost:5050을 씁니다.

## 10. AWS로 옮길 때
- EC2(메모리 8GB 이상, Langfuse까지면 16GB)에 Docker Engine을 설치하고, 저장소와 `.env`를 올려 `docker compose up -d --build`를 실행합니다.
- 외부에 여는 포트는 8501(화면) 하나면 됩니다. 나머지 화면은 SSH 터널로 봅니다.
- 나중에 관리형 서비스로 떼어 낼 때
  - Postgres → RDS (`DATABASE_URL`)
  - MinIO → S3 (`--artifacts-destination`, Langfuse S3 설정)
  - Redis → ElastiCache (`REDIS_URL`)

## 11. 알림 (Teams)
Teams Workflows의 웹훅으로 Adaptive Card를 보냅니다. 주소만 바꾸면 개인 채팅과 팀 채널을 옮길 수 있습니다.

| 받는 곳 | 환경 변수 | 언제 |
|---|---|---|
| 팀 | 팀 설정의 Teams 알림 (기본 팀은 없으면 `LUNCH_NOTIFY_TEAM_URL`) | 그 팀의 11시 협상이 시작할 때(지금 들어오면 귓속말할 수 있다는 안내와 화면 링크)와 끝났을 때 (결과 식당, 2·3순위, 화면 링크). 화면의 테스트 협상은 운영 채널로 감. 등록하지 않은 팀은 앱 안에서만 결과를 봅니다 |
| 운영 | `LUNCH_NOTIFY_OPS_URL` | 테스트 협상 결과, 협상 실패, 11시 협상을 워커가 시작하지 않음·멈춤, LLM 발언 품질 기준 넘음, 모델 롤백, 예약 작업(협상·재학습·식당 동기화·점검) 실패, 예정된 실행 없음, 새 가게·문 닫은 가게 |

**웹훅 주소 만들기**
1. Teams 왼쪽 앱 목록에서 **Workflows**를 엽니다. 보이지 않으면 웹의 make.powerautomate.com에서 만듭니다.
2. 템플릿에서 **"채팅에 웹후크 알림 보내기"**(Send webhook alerts to a chat)를 고릅니다. 채널로 받으려면 채널용 템플릿을 고릅니다.
3. **Post card in a chat or channel** 단계(분기 두 곳 모두)에서 게시자 **흐름 봇**, 위치 **흐름 봇과 채팅**, 받는 사람을 고릅니다.
   **적응형 카드** 칸은 수식 편집기(fx)로 넣어야 합니다. 그냥 입력하면 글자 그대로 들어가 "message body is invalid JSON"으로 실패합니다.
   - 반복(For each) 안: `items('For_each')?['content']`
   - 반복 밖: `string(triggerBody())`
4. 만들어진 **HTTP POST URL**을 복사해 `.env`의 `LUNCH_NOTIFY_OPS_URL`과 `LUNCH_NOTIFY_TEAM_URL`에 넣습니다(처음엔 둘 다 같은 주소여도 됩니다).
5. `docker compose up -d`로 다시 띄웁니다.

웹훅 주소를 아는 사람은 누구나 그 채팅에 글을 올릴 수 있으니 `.env` 밖으로 꺼내지 마세요.
