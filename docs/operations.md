# 운영 (docker compose)

전체 스택을 `docker compose` 하나로 띄운다. 같은 파일을 AWS EC2 같은 리눅스 서버에도 그대로 올릴 수 있다.

## 0. 준비
1. Docker Desktop(Windows·macOS) 또는 Docker Engine(리눅스)
2. 저장소 루트에 `.env`를 만들고 비밀값을 넣는다 (compose가 읽으므로 비어 있어도 파일은 있어야 한다. 커밋하지 않는다)
   - LLM: `LLM_PROVIDER=nvidia`, `NVIDIA_API_KEY`, `AGENT_MODEL`, `MEDIATOR_MODEL` (없으면 mock 발언)
   - 음식점 가져오기: `KAKAO_REST_API_KEY`, `COMPANY_ADDRESS`
3. 외부 서버에 올릴 때는 `docker-compose.yml`의 `# CHANGEME` 비밀번호를 `.env`로 바꾼다
   (`POSTGRES_PASSWORD`, `REDIS_AUTH`, `MINIO_ROOT_PASSWORD`, `LANGFUSE_*`)

## 1. 띄우기·끄기
```
docker compose up -d --build                                       # 앱 스택
LANGFUSE_ENABLED=true docker compose --profile langfuse up -d --build  # LLM 추적(Langfuse)까지
docker compose ps                                                  # 상태
docker compose logs -f worker                                      # 협상 워커 로그
docker compose down                                                # 끄기 (데이터는 볼륨에 남는다)
```
PowerShell에서는 `$env:LANGFUSE_ENABLED="true"; docker compose --profile langfuse up -d --build`.

| 화면 | 주소 |
|---|---|
| 점심 협상 | http://localhost:8501 (팀원: `http://<이 PC IP>:8501`) |
| API 문서 | http://localhost:8700/docs |
| MLflow (실험·모델 레지스트리) | http://localhost:5050 |
| Prefect (예약·재학습 실행 기록) | http://localhost:4200 |
| Langfuse (LLM 추적·평가) | http://localhost:3000 (`admin@lunch.local` / `lunch-admin`) |
| MinIO 콘솔 (모델 파일) | http://localhost:9001 (이 PC에서만, `minio` / `lunch-minio`) |

## 2. 구성

| 컨테이너 | 하는 일 |
|---|---|
| `ui` | 화면. 협상은 API에 맡기고 1초마다 진행 상황을 받아 그린다 |
| `api` | 협상 등록(큐), 상태·발언 조회, SSE |
| `worker` | 큐에서 협상을 꺼내 실행 (`docker compose up -d --scale worker=2`로 늘림) |
| `predictor` | 예상 만족도 (MLflow champion·shadow 모델, 없으면 규칙 기반) |
| `scheduler` | Prefect 예약: 평일 11:00 오늘 협상, 매일 02:00 재학습 (한국 시간) |
| `mlflow` | 실험·레지스트리 서버. 메타데이터는 Postgres, 모델 파일은 MinIO |
| `prefect-server` | 예약·파이프라인 실행 기록 |
| `migrate` | Postgres 스키마를 Alembic으로 최신화하고 끝남 |
| `postgres` | DB: `lunch`(앱), `mlflow`, `prefect`, `langfuse` |
| `redis` | 협상 큐(db 1), Langfuse 큐 |
| `minio` | S3 호환 저장소: `mlflow` 버킷(모델 파일), `langfuse` 버킷(추적 이벤트) |
| `langfuse-web`, `langfuse-worker`, `clickhouse` | LLM 추적 (profile `langfuse`) |

데이터는 볼륨 `pgdata`, `redisdata`, `miniodata`, `clickhousedata`, `reports`(감시 리포트)에 남는다.
완전히 지우려면 `docker compose down -v` (되돌릴 수 없다).

## 3. 스키마 변경 (Alembic)
- Postgres 스키마는 Alembic이 관리한다. `migrate` 컨테이너가 뜰 때마다 `lunch db upgrade`를 한 번 실행하고 끝나며, 다른 앱 컨테이너는 그 뒤에 뜬다
- 스키마의 원본은 `src/lunch/storage/migrations/versions/` 뿐이다 (기준선 0001은 고치지 않는다)
- 스키마를 바꿀 때:
  1. `uv run lunch db revision -m "설명"` → 새로 생긴 파일의 `upgrade()`·`downgrade()`에 SQL 작성 (`op.execute`, `op.add_column` 등)
  2. `docs/data_schema.md` 갱신
  3. 테스트: 템플릿 DB가 모든 마이그레이션으로 만들어지고, `tests/test_storage.py`가 내렸다 올리기를 확인한다
  4. `docker compose up -d --build` → migrate가 새 버전을 적용
- 지금 버전: `docker compose run --rm migrate lunch db current`

## 4. 처음 한 번
- 화면에서 각자 "내 프로필"을 만든다 (회사 근처 음식점 576곳은 이미지에 들어 있다)
- 음식점을 다시 가져오려면: `docker compose run --rm api lunch import-restaurants` 후 이미지를 다시 빌드
  (가져온 결과는 `data/restaurants.json`. 알레르기 관련 태그는 꼭 확인한다)

## 5. 예약 실행 (Prefect)
- 평일 11:00 `lunch-today`: 그날 참여자로 협상을 큐에 넣는다. 프로필이 있는 사람은 입력을 안 해도 모두 참여하고('오늘 빠져요'만 제외), 2명 이상일 때 하루 한 번만 돈다
- 매일 02:00 `lunch-retrain`(real): shadow 판정 → 드리프트·skew 감시 → 새 별점 50건 이상이거나 드리프트면 재학습 → 관문 → shadow 배포
- Prefect 화면 → Deployments에서 다음 실행 시각 확인, "Run"으로 바로 실행
- 시각을 바꾸려면 `src/lunch/schedule.py`의 cron을 고치고 `docker compose up -d --build scheduler`

## 6. 모델
- 실제 협상 모델은 `lunch-real`. 별점이 쌓이기 전에는 규칙 기반으로 돈다
- 파이프라인 시험(가상 팀): `docker compose run --rm api sh -c "lunch simulate --days 400 && lunch pipeline run"`
  (가상 팀은 `lunch_sim` 데이터베이스, 관문용 임시 데이터베이스는 쓰고 지운다)
- champion·shadow 별칭은 MLflow 화면 → Models → `lunch-real` / `lunch-sim`. 관문·shadow 판정 결과는 버전 태그 `gate`, `shadow_review`
- 예측 서비스는 별칭을 30초마다 확인해 재시작 없이 바꾼다

## 7. LLM 추적 (Langfuse)
- `LANGFUSE_ENABLED=true`로 띄우면 실제 LLM 협상 하나가 trace 하나로 남는다
  (협상 → 발언 차례 span → LLM 시도 generation). 다시 쓰게 한 시도는 걸린 검사와 함께 WARNING, 규칙 발언으로 대체된 차례는 ERROR
- mock 협상(가상 팀 시뮬레이션)은 남기지 않는다
- 프롬프트에 팀원 취향·비공개 메모가 들어가므로, 로컬(직접 띄운) Langfuse에만 보낸다

## 8. LLM 평가 (`lunch eval`)
프롬프트·모델·에이전트 코드를 바꿀 때 나아졌는지 숫자로 비교하고, 나빠지면 막는다.
- 케이스: `evals/cases.json` 12개 (취향이 갈리는 3·5명, 해산물 알레르기, 마라 호불호, 별점 낮은 곳, 비공개 메모,
  한마디만 입력, 미식가끼리, 같은 취향, 연속 양보, 도보 제한, 캐릭터 섞임)
- 케이스마다 `lunch_eval` 데이터베이스를 새로 만들고 날짜·예측기(규칙 기반)를 고정한다. LLM 말고는 매번 같은 조건
- 실행 (compose가 떠 있을 때, 실제 LLM):
  ```
  uv run --env-file .env lunch eval                    # 한 번씩, 약 10분
  uv run --env-file .env lunch eval --runs 2 --gate    # 두 번씩 평균, 기준값보다 나빠지면 실패
  uv run --env-file .env lunch eval --cases five_split,seafood_allergy   # 일부만
  ```
  Langfuse에도 남기려면 `LANGFUSE_ENABLED=true LANGFUSE_HOST=http://127.0.0.1:3000 LANGFUSE_PUBLIC_KEY=pk-lf-lunch-local LANGFUSE_SECRET_KEY=sk-lf-lunch-local`
- 지표: 규칙 대체율, 첫 시도 통과율, 검사 종류별 위반 수, 안전(하드 제약·비공개·별점 노출, 0이어야 함), 결과의 그룹·최저 예상 만족도,
  라운드, 설득 근거 비율, LLM 호출·토큰·시간, LLM 심사위원 점수(존댓말·논리·캐릭터·다양성, 1~5)
- 결과: `evals/results/<프롬프트 버전>.json`, MLflow `lunch-llm-eval`, Langfuse 데이터셋 `lunch-eval`(Datasets → 실행끼리 비교)
- 관문(`--gate`): `evals/baseline.json`과 비교해 안전 위반이 있거나, 규칙 대체율 +5%p, 그룹 만족도 -0.1, 심사 점수 -0.3을 넘으면 실패
- 프롬프트를 고쳐 나아졌으면 `--save-baseline`으로 기준값을 갱신해 함께 커밋한다
- CI: `prompts/`, `src/lunch/negotiation/`, `src/lunch/llm/`, `evals/`가 바뀐 커밋에서 `--runs 2 --gate` (GitLab CI 변수 `NVIDIA_API_KEY`, `AGENT_MODEL`, `MEDIATOR_MODEL` 필요)

## 9. 로컬 개발 (Docker 없이)
- DB는 Postgres 하나다. `DATABASE_URL`이 없으면 compose의 postgres(`127.0.0.1:5432`, `lunch` DB)에 붙는다
  - `lunch simulate`·`lunch train`·`lunch pipeline`의 `--db`는 데이터베이스 이름(기본 `lunch_sim`)이나 주소. 시뮬레이션은 그 데이터베이스를 지우고 새로 만든다 (운영 `lunch`는 지우지 못하게 막혀 있다)
- 테스트: `uv run python -m pytest -q` (mock LLM). Docker로 임시 Postgres를 띄우고 테스트마다 새 데이터베이스를 쓴다.
  CI처럼 서버가 있으면 `TEST_DATABASE_URL`, 실제 Redis 큐 테스트는 `TEST_REDIS_URL`
- 화면만: `uv run --env-file .env streamlit run src/lunch/ui/app.py` (`LUNCH_API_URL`이 없으면 협상을 화면 프로세스에서 직접 돌린다)
- MLflow는 `MLFLOW_TRACKING_URI`가 없으면 compose의 http://localhost:5050

## 10. AWS로 옮길 때
- EC2(메모리 8GB 이상, Langfuse까지면 16GB)에 Docker Engine을 설치하고 저장소와 `.env`를 올려 `docker compose up -d --build`
- 열 포트는 8501(화면)만. 나머지 화면은 SSH 터널로 본다
- 나중에 떼어낼 때: Postgres → RDS(`DATABASE_URL`), MinIO → S3(`--artifacts-destination`, Langfuse S3 설정), Redis → ElastiCache(`REDIS_URL`)
