# 오모먹 (lunch-agents)
서비스 이름은 "오모먹"(**오**늘 점심 **모 먹**지). 화면·문서·알림에 보이는 이름은 오모먹으로 쓰고,
내부 이름(패키지 `server`, 명령어 `lunch`, DB `lunch`, Langfuse 프로젝트 `lunch-agents`)은 그대로 둔다.

## 한 줄 요약
팀원마다 개인 AI 에이전트가 있고, 에이전트들이 서로 협상해서 점심 식당을 정한다.
식당별 "예상 만족도"는 우리가 직접 학습하는 ML 모델이 계산하고, 이 모델은 MLOps 파이프라인으로 계속 재학습된다.

## 상세 문서 (작업 전 관련 문서를 먼저 읽을 것)
- GLOSSARY.md : 도메인 용어 (발언, 검사, 위반 종류, 규칙 발언 대체)
- docs/architecture.md : 구성요소, 데이터 흐름, 여러 팀, 배포, 저장소
- docs/ml.md : 만족도 모델 (규칙·LightGBM), 모델 평가, 재학습·shadow·드리프트, 실험
- docs/llm.md : LLM 호출·검사, 두 종류의 모델, LLM 평가·운영 발언 품질
- docs/negotiation_protocol.md : 협상 라운드, 메시지 형식, 거부권, 양보 포인트
- docs/data_schema.md : 테이블 설계
- docs/roadmap.md : 0~8단계 로드맵과 단계별 완료 기준
- docs/scenarios.md : 사용자 시나리오, 시나리오 테스트 목록
- docs/troubleshooting.md : 문제·원인·해결 기록 (실패한 시도 포함)
- docs/operations.md : 호스트 PC 운영 (화면 서버, 11:00 자동 협상 작업 스케줄러)

## 현재 단계
**8단계(선택) 진행 중: Optuna, 여러 팀·카카오 로그인·팀 설정, 협업 필터링 실험(효과 작아 보류, 대신 새 사람도 모델 점수), 귓속말, 팀 기록·배지, 후보 개선(실제 방문 14일 감점·새로운 곳 한 자리), 학습 전 데이터 검사(Evidently) 완료. 남은 후보는 로드맵 8단계** (실제 별점이 쌓이기 전에는 데모 DB(lunch_demo)로 LightGBM을 돌린다. 단계가 끝나면 이 줄을 갱신할 것)

## 핵심 설계 원칙 (반드시 지킬 것)
1. 매 단계가 끝날 때 처음부터 끝까지 돌아가는 시스템이 있어야 한다.
2. 계산은 코드가, 협상은 LLM이 한다. 거리·영업 여부·하드 제약 필터와 점수 계산은 코드로 결정론적으로 처리한다.
3. 예측 함수 인터페이스는 고정한다: `predict(user_ids, restaurant_ids, context) -> dict[(user_id, restaurant_id), float]`
   - 1단계는 규칙 기반 구현, 4단계부터 ML 모델로 교체. 협상 코드는 인터페이스만 의존한다.
4. 모든 예측은 predictions 테이블에 model_version과 함께 기록한다 (재학습·평가에 필수).
5. 모든 데이터에 source(real | sim)를 남긴다.
6. 에이전트 메시지는 정해진 JSON 스키마로만 주고받는다. 모델이 지원하면 JSON 모드/function calling을 쓰고,
   아니면 응답을 파싱·검증(pydantic)한다. 형식이 깨지면 최대 4회 재시도.
7. LLM 호출은 `llm/` 모듈 한 곳에서만 한다. OpenAI 호환 클라이언트 하나로 만들고,
   `LLM_PROVIDER`(mock | nvidia) 설정만으로 교체 가능해야 한다. 협상 코드는 provider를 몰라야 한다.
   - nvidia: NVIDIA Build 무료 엔드포인트 (실사용·데모용). 분당 요청 제한(약 40 RPM)이 있으므로
     클라이언트에 요청 속도 제한과 429/5xx 응답 시 지수 백오프 재시도를 반드시 넣는다.
   - mock: 고정 응답 (단위 테스트·기능 개발용, 기본값)
8. 프롬프트는 코드에 하드코딩하지 않고 `prompts/` 폴더의 파일로 관리한다 (버전 관리 대상).

## 기술 스택 (단계별로 단순 → 고도화)
- 언어/환경: Python 3.11+ (로컬은 3.13: 3.11/3.12는 경로의 한글 때문에 editable 설치 .pth를 못 읽음), uv
- LLM: NVIDIA Build 무료 엔드포인트 (OpenAI 호환 API, `openai` 파이썬 SDK 사용)
  - base_url: https://integrate.api.nvidia.com/v1, 키는 build.nvidia.com에서 발급 (nvapi- 로 시작)
  - 개인 에이전트 `AGENT_MODEL`, 중재자 `MEDIATOR_MODEL` 환경 변수로 지정 (모델 ID는 build.nvidia.com/models에서 확인)
  - 무료 등급은 프로토타이핑 용도이며 제한·정책이 바뀔 수 있음. 호출 수를 아끼는 설계를 우선한다
  - 대량 시뮬레이션은 LLM 대신 규칙 기반 협상으로 돌리는 것을 기본으로 한다 (3단계)
- 저장소: Postgres 하나 (운영 lunch, 가상 팀 lunch_sim, MLflow, Prefect, Langfuse, 테스트까지). 스키마는 Alembic. MinIO(모델 파일).
  SQL은 ? 자리표시로 쓰고(storage/pg.py가 바꿔 준다), 날짜 계산은 파이썬 storage.db.ts()로
- 화면: Streamlit (2단계~) → React·TypeScript·Vite·Tailwind CSS (`web/`, nginx가 화면 파일과 `/api` 전달)
- ML: LightGBM (4단계~), MLflow 실험·레지스트리 (4단계~)
- 예측 서비스: 함수 (1~4단계) → FastAPI 별도 서버 (5단계~)
- 파이프라인: Prefect (6단계~, 11:00 협상·02:00 재학습 예약), Evidently 드리프트 감지 (7단계~)
- 배포: docker compose (web, api, worker, predictor, scheduler, mlflow, prefect-server, postgres, redis, minio, langfuse)
- 협상 실행: API가 Redis 큐(RQ)에 넣고 워커가 돌린다. LLM 추적은 Langfuse (llm/tracing.py, LANGFUSE_ENABLED)
- CI: GitLab CI (.gitlab-ci.yml), GitHub Actions (.github/workflows/ci.yml). 같은 검사이므로 한쪽을 바꾸면 다른 쪽도 고친다

## 폴더 구조 (목표)
```
Food/                    # 저장소 루트
  CLAUDE.md
  docs/
  web/                   # 화면 (React): src/App.tsx, Onboarding.tsx(로그인·팀), Team.tsx(팀 설정), screens.tsx, Negotiation.tsx, Stats.tsx(팀 기록), lib.ts, api.ts. 앱 API만 부른다
  data/                  # 로컬 전용 (git·이미지에 없음): restaurants.json(기본 팀 초기 식당), 시뮬레이션 정답, 감시 리포트
  prompts/               # agent.md, mediator.md, note.md, judge.md, quote.md
  evals/                 # cases.json (LLM 평가 케이스), baseline.json (관문 기준값)
  server/                # 백엔드 (파이썬 패키지 server, 명령어는 lunch). 화면은 web/
    negotiation/         # engine.py, agents.py, mediator.py, protocol.py
    predictor/           # interface.py, rule_based.py, lgbm.py (MLflow champion 모델), remote.py (예측 서비스 호출)
    ml/                  # features.py (학습·예측 공용 피처), train.py (lunch train), registry.py (MLflow 별칭·태그·버전 이름은 여기서만)
    llm/                 # client.py (OpenAI 호환), mock.py, rate_limit.py, tracing.py (Langfuse)
    storage/             # db.py, pg.py (Postgres 연결), migrate.py + migrations/ (Alembic, 스키마의 원본)
    auth.py              # 카카오 로그인(OAuth)·서명한 세션 쿠키 (DB에는 kakao_id만)
    teams.py             # 팀 만들기(주소 → 좌표 → 근처 식당), 초대 코드, 팀별 식당 동기화
    preferences.py       # 오늘의 취향 질문과 답변 → 태그·제약 변환 규칙
    note.py              # 오늘의 한마디(자유 입력) → 취향 답변 (LLM 해석, 계산은 코드)
    daily.py             # 하루 한 번 협상 (run-today, 화면 버튼 공용)
    simulate.py          # 가상 팀원 시뮬레이터 (lunch simulate, data/sim.db)
    service.py           # 예측 서비스 FastAPI (lunch serve)
    api.py               # 앱 API FastAPI (lunch api): 화면이 쓰는 모든 읽기·쓰기, 협상 등록·진행 상황
    worker.py            # 협상 워커 (lunch worker): Redis 큐
    schedule.py          # Prefect 예약 (lunch schedule): 11:00 협상, 02:00 재학습, 03:00 백업
    backup.py            # DB 백업 (lunch db backup): pg_dump → MinIO, 복원 확인
    cleanup.py           # 정리 (일요일 예약): 오래된 리포트·남은 임시 DB
    stats.py             # 팀 기록: 이달의 배지·자주 간 곳·주별 별점, 이번 주 명대사 (금요일 예약, lunch quote)
    notify.py            # Teams 알림 (팀용·운영용 웹훅)
    kakao.py             # 카카오 로컬 API 음식점 가져오기·주간 동기화
    pipeline.py          # 재학습 파이프라인 Prefect flow (lunch pipeline run|serve)
    monitor.py           # 드리프트 감시·주입 실험 (lunch monitor check|experiment)
    evaluate.py          # LLM 평가 (lunch eval): evals/cases.json, 지표·심사위원(prompts/judge.md)·관문
    cli.py               # lunch negotiate / run-today / import-restaurants / simulate / train / serve / pipeline / monitor / api / worker / schedule / eval / db / model
  tests/
    scenarios/           # 시나리오 회귀 테스트
  Dockerfile, docker-compose.yml, docker/
```

## 작업 규칙
- 새 단계나 큰 기능은 먼저 계획을 제시하고 승인을 받은 뒤 구현한다.
- 기능 하나가 동작하면 커밋한다. 커밋 메시지는 한국어로 간결하게.
- 커밋 메시지 형식: `[TAG] 요약` (태그는 대문자). 예: `[FEAT] 로그인 함수 구현`
  - FEAT: 새로운 기능 추가
  - FIX: 버그 수정
  - DOCS: 문서 수정
  - STYLE: 코드 스타일 변경 (코드 포매팅, 세미콜론 누락 등)
  - DESIGN: 사용자 UI 디자인 변경 (CSS 등)
  - TEST: 테스트 코드, 리팩토링 (Test Code)
  - REFACTOR: 리팩토링 (Production Code)
  - BUILD: 빌드 파일 수정
  - CI: CI 설정 파일 수정
  - PERF: 성능 개선
  - CHORE: 자잘한 수정이나 빌드 업데이트
  - RENAME: 파일 혹은 폴더명을 수정만 한 경우
  - REMOVE: 파일을 삭제만 한 경우
- 커밋 메시지에 Co-Authored-By 등 attribution 줄을 넣지 않는다.
- API 키 등 비밀값은 .env에만 둔다. .env는 절대 커밋하지 않는다.
- 스키마를 바꾸면 Alembic 마이그레이션(lunch db revision)을 추가하고 docs/data_schema.md를 고친다. 기준선 0001은 고치지 않는다.
- 테스트는 Postgres에서 돈다 (tests/conftest.py가 Docker로 임시 서버를 띄우고 테스트마다 새 데이터베이스를 준다).
- 화면을 바꾸면 `web/`에서 `npm test`와 `npm run build`(타입 검사)를 돌린다. 화면 흐름이나 API 경로를 바꾸면 이미지를 다시 빌드하고 `npm run e2e`(끝-끝 테스트)도 돌린다.
- 테스트는 기본적으로 mock LLM으로 돌린다. 실제 API를 쓰는 테스트는 별도 표시(marker)로 분리한다.
- 프롬프트·에이전트·LLM 코드를 바꾸면 `lunch eval --runs 2 --gate`로 기준값(evals/baseline.json)과 비교한다. 나아졌으면 --save-baseline으로 갱신해 함께 커밋한다.
- 실제 LLM 호출 횟수·토큰·지연 시간을 messages 테이블에 기록해서 무료 한도 사용량을 파악할 수 있게 한다.
- 문제를 해결하거나 시도가 실패하면 docs/troubleshooting.md에 증상·원인·해결·결과(수치, 커밋)를 남긴다. 실패한 시도도 적는다.
- 코드는 최소한으로 작성하되, LLM 응답 형식 오류·API 실패에 대한 에러 처리는 반드시 넣는다.
