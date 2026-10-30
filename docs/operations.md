# 운영 (docker compose)

전체 스택을 `docker compose` 하나로 띄운다. 같은 파일을 AWS EC2 같은 리눅스 서버에도 그대로 올릴 수 있다.

## 0. 준비
1. Docker Desktop(Windows·macOS) 또는 Docker Engine(리눅스)
2. `.env`에 비밀값 (`.env.example` 참고, 커밋하지 않는다)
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
- 스키마를 바꿀 때:
  1. `src/lunch/storage/schema.sql` 수정 (SQLite: 테스트·로컬·시뮬레이션용)
  2. `DATABASE_URL=postgresql://... uv run lunch db revision -m "설명"` → `storage/migrations/versions/`에 생긴 파일의 `upgrade()`·`downgrade()`에 SQL 작성 (`op.execute`, `op.add_column` 등)
  3. `tests/test_postgres.py`의 `test_alembic_schema_matches_schema_sql`이 둘이 같은지 확인한다 (CI에서도 돈다)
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
- 파이프라인 시험(가상 팀): `docker compose run --rm api sh -c "lunch simulate --days 400 --db data/sim.db && lunch pipeline run --db data/sim.db --source sim"`
- champion·shadow 별칭은 MLflow 화면 → Models → `lunch-real` / `lunch-sim`. 관문·shadow 판정 결과는 버전 태그 `gate`, `shadow_review`
- 예측 서비스는 별칭을 30초마다 확인해 재시작 없이 바꾼다

## 7. LLM 추적 (Langfuse)
- `LANGFUSE_ENABLED=true`로 띄우면 실제 LLM 협상 하나가 trace 하나로 남는다
  (협상 → 발언 차례 span → LLM 시도 generation). 다시 쓰게 한 시도는 걸린 검사와 함께 WARNING, 규칙 발언으로 대체된 차례는 ERROR
- mock 협상(가상 팀 시뮬레이션)은 남기지 않는다
- 프롬프트에 팀원 취향·비공개 메모가 들어가므로, 로컬(직접 띄운) Langfuse에만 보낸다

## 8. 로컬 개발 (Docker 없이)
- 테스트: `uv run python -m pytest -q` (SQLite·mock LLM). Postgres·Redis 통합 테스트는 `TEST_DATABASE_URL`, `TEST_REDIS_URL`이 있을 때만
- 화면만: `uv run --env-file .env streamlit run src/lunch/ui/app.py` (`LUNCH_API_URL`이 없으면 협상을 화면 프로세스에서 직접 돌린다)
- DB는 `DATABASE_URL`(postgresql://)이 있으면 Postgres, 없으면 `LUNCH_DB_PATH` 또는 `data/lunch.db`(SQLite)

## 9. AWS로 옮길 때
- EC2(메모리 8GB 이상, Langfuse까지면 16GB)에 Docker Engine을 설치하고 저장소와 `.env`를 올려 `docker compose up -d --build`
- 열 포트는 8501(화면)만. 나머지 화면은 SSH 터널로 본다
- 나중에 떼어낼 때: Postgres → RDS(`DATABASE_URL`), MinIO → S3(`--artifacts-destination`, Langfuse S3 설정), Redis → ElastiCache(`REDIS_URL`)
