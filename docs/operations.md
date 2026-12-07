# 운영 (docker compose)

전체 스택을 `docker compose` 하나로 띄웁니다. AWS EC2 같은 리눅스 서버에도 같은 파일을 씁니다.

## 0. 준비
1. Docker Desktop(Windows·macOS) 또는 Docker Engine(리눅스)
2. 저장소 루트에 `.env`를 만듭니다(비어 있어도 필요, 커밋 금지).
3. 외부 서버에서는 `docker-compose.yml`의 `# CHANGEME` 비밀번호(`POSTGRES_PASSWORD`, `REDIS_AUTH`, `MINIO_ROOT_PASSWORD`, `LANGFUSE_*`)를 `.env` 값으로 바꿉니다.

| 변수 | 용도 |
|---|---|
| `LLM_PROVIDER=nvidia`, `NVIDIA_API_KEY`, `AGENT_MODEL`, `MEDIATOR_MODEL` | LLM. 없으면 mock 발언 |
| `KAKAO_REST_API_KEY`, `KAKAO_CLIENT_SECRET`(카카오 앱에서 클라이언트 시크릿을 켰으면 필수) | 카카오 식당 가져오기·로그인 공용 |
| `COMPANY_ADDRESS` | 기본 팀 위치 |
| `SESSION_SECRET` | 로그인 세션. 없으면 API 재시작마다 모두 로그아웃. 생성: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `LUNCH_UI_URL` | 화면 주소. 카카오 Redirect URI(없으면 `http://localhost:8501`), 알림의 화면 링크(없으면 링크 없음) |
| `LUNCH_NOTIFY_TEAM_URL`, `LUNCH_NOTIFY_OPS_URL` | Teams 알림: 기본 팀 협상 결과(다른 팀은 팀 설정에서 등록), 운영(실패·이상). 없으면 로그만. [11. 알림](#11-알림-teams) |

## 1. 띄우기·끄기
```
docker compose up -d --build                                       # 앱 스택
LANGFUSE_ENABLED=true docker compose --profile langfuse up -d --build  # LLM 추적(Langfuse)까지
docker compose ps                                                  # 상태
docker compose logs -f worker                                      # 협상 워커 로그
docker compose down                                                # 끄기 (데이터는 볼륨에 남음)
```
- PowerShell: `$env:LANGFUSE_ENABLED="true"; docker compose --profile langfuse up -d --build`
- Langfuse 묶음(약 2.4GB)은 `docker compose stop`으로 안 꺼집니다: `docker compose --profile langfuse stop langfuse-web langfuse-worker clickhouse`
- 이 PC의 Docker(WSL) 한도: 메모리 10GB, 8스레드 (`C:\Users\<사용자>\.wslconfig`). 바꾸면 `docker compose stop` → `wsl --shutdown` → Docker Desktop 재시작 → `docker compose up -d`.

| 화면 | 주소 |
|---|---|
| 오모먹 화면 | http://localhost:8501 (팀원: `http://<이 PC IP>:8501`) |
| API 문서 | http://localhost:8700/docs |
| MLflow (실험·모델 레지스트리) | http://localhost:5050 |
| Prefect (예약·재학습 실행 기록) | http://localhost:4200 |
| Langfuse (LLM 추적·평가) | http://localhost:3000 (`admin@lunch.local` / `lunch-admin`) |
| MinIO 콘솔 (모델 파일) | http://localhost:9001 (`minio` / `lunch-minio`) |

다른 PC에서는 8501만 열립니다. API는 인증이 없어 화면의 nginx가 내부망(`api:8700`)으로만 넘깁니다.

## 2. 구성

| 컨테이너 | 하는 일 |
|---|---|
| `web` | 화면 (React, nginx). `/api/`로 앱 API만 부름. DB·`.env` 없음 |
| `api` | 화면의 모든 읽기·쓰기, 협상 등록(큐), 상태·발언 조회, SSE |
| `worker` | 큐의 협상 실행. `docker compose up -d --scale worker=2`로 늘려도 그날 실제 협상은 날짜 잠금으로 하나 |
| `predictor` | 예상 만족도 (MLflow champion·shadow, 없으면 규칙 기반) |
| `scheduler` | Prefect 예약 ([5](#5-예약-실행-prefect)) |
| `mlflow` | 실험·레지스트리. 메타데이터 Postgres, 모델 파일 MinIO |
| `prefect-server` | 예약·파이프라인 실행 기록 |
| `migrate` | Alembic으로 스키마 최신화 후 종료 |
| `postgres` | DB: `lunch`(앱), `mlflow`, `prefect`, `langfuse` |
| `redis` | 협상 큐(db 1), Langfuse 큐 |
| `minio` | S3 호환: `mlflow`(모델 파일), `langfuse`(추적 이벤트), `backups`(DB 백업) 버킷 |
| `langfuse-web`, `langfuse-worker`, `clickhouse` | LLM 추적 (profile `langfuse`) |

볼륨: `pgdata`, `redisdata`, `miniodata`, `clickhousedata`, `clickhouselogs`, `reports`(감시 리포트).
`docker compose down -v`는 볼륨까지 지웁니다. **되돌릴 수 없습니다.**

## 3. 스키마 변경 (Alembic)
- `migrate` 컨테이너가 뜰 때마다 `lunch db upgrade`를 실행하고 끝납니다. 다른 앱 컨테이너는 그 뒤에 뜹니다.
- 원본은 `server/storage/migrations/versions/`뿐입니다. 기준선 0001은 고치지 않습니다.
- 순서
  1. `uv run lunch db revision -m "설명"` → `upgrade()`·`downgrade()`에 SQL (`op.execute`, `op.add_column` 등)
  2. `docs/data_schema.md` 수정
  3. 테스트: 템플릿 DB가 모든 마이그레이션으로 만들어지고, `tests/test_storage.py`가 내렸다 올리기를 확인합니다.
  4. `docker compose up -d --build` → migrate가 적용합니다.
- 지금 버전: `docker compose run --rm migrate lunch db current`

### 백업과 복원
- 바로 백업: `docker compose exec scheduler lunch db backup`
- 목록: MinIO 콘솔(http://localhost:9001) → `backups` 버킷, `{DB}/{UTC 시각}.dump`
- 되살리기 (앱을 멈추고, 파일이 `lunch.dump`일 때)
  ```
  docker compose stop web api worker scheduler predictor
  docker compose cp lunch.dump postgres:/tmp/lunch.dump
  docker compose exec postgres pg_restore -U lunch -d lunch --clean --if-exists --no-owner /tmp/lunch.dump
  docker compose up -d
  ```

## 4. 처음 한 번
### 카카오 로그인 켜기
식당 검색과 같은 카카오 앱(developers.kakao.com → 내 애플리케이션), 왼쪽 **≡ 메뉴**에서 합니다.
1. **제품 설정 → 카카오 로그인 → 일반**: 사용 설정 상태 **ON** (OFF면 `KOE004`)
2. **앱 설정 → 앱 → 플랫폼 키 → REST API 키** (`KAKAO_REST_API_KEY`와 같은 키)
   - **카카오 로그인 리다이렉트 URI**: `http://localhost:8501/api/auth/kakao/callback` → [저장]. 한 글자라도 다르면 `KOE006`.
     다른 주소로 열면 `LUNCH_UI_URL` 기준으로 등록합니다 (예: `http://<이 PC IP>:8501/api/auth/kakao/callback`)
   - **클라이언트 시크릿**: 기본으로 켜져 있어 필수입니다. 코드를 `KAKAO_CLIENT_SECRET`에 넣습니다.
3. **제품 설정 → 카카오 로그인 → 동의항목**: 닉네임 [설정] → 필수 동의. 다른 항목은 켜지 않습니다.
4. `.env`에 `SESSION_SECRET`을 넣고 `docker compose up -d`

서버 방식(REST API)이라 Web 플랫폼·JavaScript 키는 필요 없습니다.

### 팀 만들기와 초대
- **새 팀 만들기**: 로그인 → 팀 이름·회사 이름·회사 주소·내 이름 → 워커가 반경 800m 음식점을 카카오에서 가져옵니다(수십 초) → "내 프로필"에 못 먹는 것·좋아하는 음식을 넣습니다.
- **팀원 초대**: 링크(`/?join=<코드>`) 복사. 받은 사람은 로그인 뒤 이름만 넣습니다. 프로필이 이미 있으면 로그인만 합니다.
- **팀 설정**: 이름·회사·주소 수정, 초대 링크 재발급(샜을 때), Teams 웹훅 등록. 주소를 바꾸면 새 동네 식당을 가져오고 예전 식당은 뺍니다.
- **팀 설정 → 팀원**: 누구나 팀원을 내보내고, **팀 나가기**로 나갑니다. 기록은 팀에 남고 그 카카오 계정은 다른 팀에 갈 수 있습니다.
- 기본 팀 `t_default`(여러 팀 이전 팀)의 데모 팀원(지훈·수아 등)은 카카오와 연결되지 않고 초대 링크로 가져갈 수 없습니다. 초대 코드: `docker compose exec postgres psql -U lunch -d lunch -tAc "SELECT invite_code FROM teams WHERE id = 't_default'"`
- 식당 즉시 동기화: 팀 설정에서 주소를 바꿔 저장하면 새로 가져옵니다(같은 주소면 그대로). 기본 팀은 `docker compose run --rm api lunch import-restaurants`(`COMPANY_ADDRESS` 기준)입니다. 변경은 `restaurant_changes`에 팀별로 남습니다. 새 가게의 알레르기 태그는 직접 확인합니다.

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

- `lunch-today`: 프로필이 있으면 입력 없이 참여합니다('오늘 빠져요' 제외). 2명 이상, 하루 한 번입니다. 2분 안에 워커가 안 꺼내거나 20분 안에 안 끝나면 실패하고 운영 알림을 보냅니다.
- `lunch-retrain`(real): shadow 판정 → 드리프트(취향 변화)·skew(피처 계산 어긋남) 감시 → 새 별점 50건 이상이면 재학습, 드리프트면 바뀐 뒤 별점 150건이 쌓인 뒤 재학습(shadow 판정 중이면 건너뜀)(Optuna 30가지, `server/schedule.py`의 `TUNE_TRIALS`) → 관문 → shadow 배포
- `db-backup`: 지금 앱 DB(`lunch`, 데모 모드면 `lunch_demo`)와 `mlflow`를 `pg_dump` → MinIO `backups`. 올리기 전 `lunch_restore_check`에 앱 DB를 되살려 표마다 행 수를 비교합니다. 14일 지난 백업은 지웁니다.
- `schedule-check`: 예약마다 앞으로 잡힌 실행이 있는지 봅니다(스케줄러가 조용히 죽으면 생기지 않습니다).
- `weekly-quote`: 그 주 실제 협상 발언(규칙 발언 제외) 중 하나를 LLM이 골라 `weekly_quotes`에 저장합니다. 발언 없는 팀은 건너뜁니다. 수동: `docker compose exec scheduler lunch quote`
- `cleanup`: 30일 지난 `data/reports/drift-*.html`, 남은 임시 DB(`lunch_gate_*`, `lunch_restore_check`)를 지웁니다. 협상·예측·별점 행은 재학습·드리프트 감시용이라 지우지 않습니다.
- `restaurants-sync`: 추가·문 닫음·다시 엶·변경. 한 팀에서 10% 넘게 사라지면 그 팀만 반영하지 않고 실패합니다. `KAKAO_REST_API_KEY`가 필요하고, 좌표가 없는 기본 팀은 `.env`의 `LUNCH_ORIGIN` 또는 `COMPANY_ADDRESS`를 씁니다.
- 예약 작업이 실패하면 모두 운영 알림으로 갑니다. `schedule-check`에서 잡힌 실행이 없을 때도 마찬가지입니다.
- Prefect → Deployments: 다음 실행 시각, "Run"으로 즉시 실행
- 시각 변경: `server/schedule.py`의 cron 수정 → `docker compose up -d --build scheduler`

## 6. 모델
champion(지금 쓰는 모델)·shadow(점수만 기록하는 시험 모델)·관문: [만족도 모델: MLOps 구성](ml.md#mlops-구성)
- 실제 협상 모델은 `lunch-real`. 별점이 쌓이기 전에는 규칙 기반입니다.
- 가상 팀 시험: `docker compose run --rm api sh -c "lunch simulate --days 400 && lunch pipeline run"` (`lunch_sim` DB, 관문용 임시 DB는 쓰고 지웁니다)
- 별칭: MLflow → Models → `lunch-real` / `lunch-sim`. 관문·shadow 판정: 버전 태그 `gate`, `shadow_review`
- 예측 서비스는 30초마다 별칭을 확인해 재시작 없이 모델을 바꿉니다.
- 수동 튜닝: `docker compose run --rm api lunch train --db lunch_demo --source real --tune 30` (기본·고른 설정의 검증 오차, 고른 설정값을 출력합니다). `--tune`이 없으면 `PARAMS`를 씁니다.
- 데이터 지문: MLflow 실행 **Datasets**(행 수, 스키마, 지문), 버전 태그 `train_data`(지문, 날짜 범위). 지문이 같으면 같은 데이터입니다.
- 되돌리기: `docker compose exec api lunch model rollback` (직전 champion, 또는 `--to 3`). 직전 champion에는 태그 `previous_champion`, 내린 버전에는 `rolled_back`이 붙습니다. 운영 알림을 보냅니다.

### 데모 DB와 운영 전환
데모 DB는 지금 팀원·식당으로 가상 협상·별점을 채운 DB입니다. 실제 별점 없이 LightGBM 추천을 봅니다.
- 만들기: `docker compose run --rm api lunch demo` → `lunch_demo`에 약 6개월(평일 130일) 채우고 학습합니다. 팀원·프로필은 `lunch`에서 가져오고, 숨은 취향은 프로필 + 노이즈입니다.
- 켜기: `.env`에 `LUNCH_DB=lunch_demo` → `docker compose up -d`
- 모델 이름은 DB를 따릅니다: `lunch` → `lunch-real`, `lunch_demo` → `lunch-real-demo`. 재학습·드리프트 감시도 같은 짝입니다.
- **운영 시작**: `LUNCH_DB`를 지우거나 `lunch`로 → `docker compose up -d`. 빈 `lunch` DB와 `lunch-real`만 쓰고, 별점이 쌓일 때까지 규칙 기반입니다.

## 7. LLM 추적 (Langfuse)
- `LANGFUSE_ENABLED=true`면 실제 LLM 협상 하나가 trace 하나입니다: 협상 → 발언 차례(span) → LLM 시도(generation)
- 다시 쓰게 한 시도는 걸린 검사와 함께 WARNING, 규칙 발언으로 대체된 차례는 ERROR로 남습니다.
- mock 협상(가상 팀 시뮬레이션)은 남기지 않습니다.
- 프롬프트에 취향·비공개 메모가 들어가므로 직접 띄운 로컬 Langfuse에만 보냅니다.

### 운영 LLM 품질
- 발언마다 시도 횟수·대체 이유(`messages.attempts`, `fallback`)를 남겨, 평가(`lunch eval`) 지표를 실제 협상으로 봅니다.
- 협상 하나의 규칙 대체율이 15%, API 실패율이 10%를 넘으면 운영 알림을 보냅니다. 평가 기준값의 대체율은 1% 안팎이므로 모델 변경이나 프롬프트 고장을 뜻합니다.
- 최근 품질: `docker compose exec api lunch monitor llm --days 7` (대체된 차례의 마지막 위반 종류 포함)

## 8. LLM 평가 (`lunch eval`)
프롬프트·모델·에이전트 코드 변경을 숫자로 비교하고, 나빠지면 막습니다.

- **케이스** `evals/cases.json` 12개: 취향이 갈리는 3명·5명, 해산물 알레르기, 마라 호불호, 별점 낮은 곳, 비공개 메모, 한마디만 입력, 미식가끼리, 같은 취향, 연속 양보, 도보 제한, 캐릭터 섞임
- 케이스마다 `lunch_eval` DB를 새로 만들고 날짜·예측기(규칙 기반)를 고정합니다. LLM 말고는 조건이 같습니다.
- 속도 제한 `LLM_MAX_RPM`(기본 분당 35회)은 워커·API·평가가 Redis 하나로 함께 셉니다. Redis에 닿지 않으면 프로세스마다 따로 셉니다.
- **실행** (compose가 떠 있을 때, 실제 LLM):
  ```
  uv run --env-file .env lunch eval                    # 한 번씩, 약 10분
  uv run --env-file .env lunch eval --runs 2 --gate    # 두 번씩 평균, 기준값보다 나빠지면 실패
  uv run --env-file .env lunch eval --cases five_split,seafood_allergy   # 일부만
  ```
  Langfuse에도 남기기: `LANGFUSE_ENABLED=true LANGFUSE_HOST=http://127.0.0.1:3000 LANGFUSE_PUBLIC_KEY=pk-lf-lunch-local LANGFUSE_SECRET_KEY=sk-lf-lunch-local`을 앞에 붙입니다.
- **지표**: 규칙 대체율·첫 시도 통과율·위반 종류별 수(검사의 이름표 기준) / 안전: 하드 제약·비공개·별점 노출(0이어야 함) / 그룹·최저 예상 만족도, 라운드 수, 설득 근거 비율 / LLM 호출·토큰·시간 / 심사위원 점수: 존댓말·논리·캐릭터·다양성(1~5)
- **결과**: `evals/results/<프롬프트 버전>.json`, MLflow `lunch-llm-eval`, Langfuse 데이터셋 `lunch-eval`(Datasets에서 실행 비교)
- **관문**(`--gate`, `evals/baseline.json` 대비) 실패(종료 코드 1): 안전 위반 1건 이상, 규칙 대체율 +5%p 초과, 그룹 만족도 -0.1 초과, 심사 점수 -0.3 초과 중 하나. 나아졌으면 `--save-baseline`으로 갱신해 함께 커밋합니다.
- **판정 불가**(종료 코드 3, API 사정): 발언 차례 10% 넘게 API 한도·장애로 규칙 발언(`api_error_rate`), 또는 `--timeout`(초) 초과. 관문 판정·기준값 갱신을 하지 않습니다.
- **언제**: 프롬프트·에이전트·LLM·협상 코드를 바꾸면 개발 PC에서 `lunch eval --runs 2 --gate` 후 커밋합니다. 24회에 약 70분 걸립니다.
- **CI**: GitLab 수동 버튼(`llm-eval`)으로만 돌립니다. 1시간 넘게 걸려 무료 CI 시간(월 400분)을 아낍니다. CI 변수 `NVIDIA_API_KEY`가 있으면 버튼이 생깁니다. `AGENT_MODEL`, `MEDIATOR_MODEL`, `RESTAURANTS_JSON`(파일 타입, `data/restaurants.json` 내용)도 넣습니다. 작업은 2시간이면 끊깁니다. 판정 불가는 경고로만 남습니다.
  GitHub Actions에서는 **Actions → CI → Run workflow**로 돌립니다. 저장소 Secrets에 같은 세 값과 `RESTAURANTS_JSON`(파일 내용)을 넣습니다. 결과는 실행 화면의 `eval-results`로 받습니다.

## 9. 로컬 개발 (Docker 없이)
- `DATABASE_URL`이 없으면 compose의 postgres(`127.0.0.1:5432`, `lunch` DB)에 붙습니다.
- `lunch simulate`·`lunch train`·`lunch pipeline`의 `--db`: DB 이름(기본 `lunch_sim`) 또는 주소입니다. 시뮬레이션은 그 DB를 지우고 새로 만듭니다(운영 `lunch`는 막혀 있습니다).
- 테스트: `uv run python -m pytest -q` (mock LLM, Docker 임시 Postgres, 테스트마다 새 DB). 서버가 이미 있으면(CI) `TEST_DATABASE_URL`, 실제 Redis 큐 테스트는 `TEST_REDIS_URL`을 씁니다.
- 화면 테스트: `cd web && npm test` (단위), `npm run e2e` (끝-끝: 운영과 따로 뜨는 테스트 스택 127.0.0.1:8601에 실제 브라우저. 먼저 `docker compose build api web`)
- 화면 띄우기: API와 워커를 먼저 띄웁니다. 카카오 앱 없이 시험하려면 API를 `AUTH_DEV=1`로 띄워 개발용 로그인을 씁니다(운영에서는 끕니다).
  ```
  uv run --env-file .env lunch api        # http://localhost:8700
  uv run --env-file .env lunch worker     # 협상 실행 (Redis 필요)
  cd web && npm install && npm run dev    # http://localhost:5173, /api는 127.0.0.1:8700으로
  ```
- MLflow: `MLFLOW_TRACKING_URI`가 없으면 http://localhost:5050

## 10. AWS로 옮길 때
- EC2(메모리 8GB 이상, Langfuse까지면 16GB)에 Docker Engine 설치 → 저장소·`.env` 올리기 → `docker compose up -d --build`
- 외부 포트는 8501(화면) 하나입니다. 나머지는 SSH 터널로 봅니다.
- 관리형으로 떼어 낼 때: Postgres → RDS (`DATABASE_URL`), MinIO → S3 (`--artifacts-destination`, Langfuse S3 설정), Redis → ElastiCache (`REDIS_URL`)

## 11. 알림 (Teams)
Teams Workflows 웹훅으로 Adaptive Card를 보냅니다. 주소만 바꾸면 개인 채팅↔팀 채널을 옮깁니다.

| 받는 곳 | 주소 | 언제 |
|---|---|---|
| 팀 | 팀 설정의 Teams 알림 (기본 팀은 없으면 `LUNCH_NOTIFY_TEAM_URL`) | 11시 협상 시작(귓속말 안내, 화면 링크)·끝(결과 식당, 2·3순위, 화면 링크). 미등록 팀은 앱에서만 봅니다 |
| 운영 | `LUNCH_NOTIFY_OPS_URL` | 화면의 테스트 협상 결과, 협상 실패, 11시 협상 미시작·멈춤, LLM 발언 품질 기준 초과, 모델 롤백, 예약 작업(협상·재학습·식당 동기화·점검) 실패, 예정된 실행 없음, 새 가게·문 닫은 가게 |

**웹훅 주소 만들기**
1. Teams 왼쪽 앱 목록에서 **Workflows**를 엽니다. 없으면 make.powerautomate.com에서 만듭니다.
2. 템플릿 **"채팅에 웹후크 알림 보내기"**(Send webhook alerts to a chat)를 고릅니다. 채널이면 채널용 템플릿을 고릅니다.
3. **Post card in a chat or channel** 단계(분기 두 곳 모두): 게시자 **흐름 봇**, 위치 **흐름 봇과 채팅**, 받는 사람 선택.
   **적응형 카드** 칸은 수식 편집기(fx)로 넣습니다. 그냥 입력하면 "message body is invalid JSON"으로 실패합니다.
   - 반복(For each) 안: `items('For_each')?['content']`
   - 반복 밖: `string(triggerBody())`
4. **HTTP POST URL**을 `.env`의 `LUNCH_NOTIFY_OPS_URL`과 `LUNCH_NOTIFY_TEAM_URL`에 넣습니다(처음엔 같은 주소여도 됩니다). 이 주소만 있으면 누구나 그 채팅에 글을 올릴 수 있어서 API 키처럼 `.env`에만 둡니다.
5. `docker compose up -d`
