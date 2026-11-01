# 로드맵

원칙: 단계가 끝날 때마다 처음부터 끝까지 돌아가는 시스템이 있어야 합니다.

## 0. 준비와 데이터 설계 ✅
- 저장소, uv, .env, CLAUDE.md, 스키마(docs/data_schema.md)
- 완료 기준: 빈 프로젝트가 실행되고 DB 테이블이 만들어짐

## 1. 협상 엔진 (CLI) ✅
- 페르소나 3명, 식당 15곳 샘플 데이터
- 라운드 구조, JSON 메시지, 거부권, 중재자 판정, 양보 포인트
- 예측 인터페이스 고정 + 규칙 기반 구현
- OpenAI 호환 LLM 클라이언트 (mock / nvidia), 속도 제한·재시도
- 완료 기준: 명령어 한 줄로 협상이 끝까지 돌고, 발언·예측이 DB에 남음

## 2. 화면 ✅
- Streamlit: 오늘의 취향·한마디 입력, 라운드별 원형 탁자 장면, 결과 카드, 별점
- 완료 기준: 팀원이 매일 쓰고 별점이 쌓임

## 3. 시뮬레이터 ✅
- 가상 팀원 6명(실제 팀 규모) + 숨은 효용 함수(코드)
- 대량 협상 → 효용 함수 + 노이즈로 별점 생성 (source=sim)
- 대량 실행은 규칙 기반 협상으로 하고, NVIDIA 엔드포인트는 소량 검증에만 씀
- 파이프라인 검증용입니다. 실제 예측 모델은 실제 데이터(source=real)로만 학습합니다.
- 완료 기준: 수천 건의 별점 데이터 (`lunch simulate`)

## 4. 첫 ML 모델 ✅
- LightGBM 만족도 예측, 규칙 기반과 비교, MLflow 실험 기록
- 더 나으면 predict 구현을 교체
- 완료 기준: 모델이 규칙 기반보다 정확하고 협상에 쓰임
  - 달성 (sim): 평가 MAE 0.43 (규칙 기반 1.11), ML로 협상하면 평균 만족도 3.54 → 4.35
  - 실제 협상용 모델(`lunch-real`)은 실제 별점이 쌓이면 `lunch train --db lunch --source real`로 학습합니다.

## 5. 예측 서비스 분리 ✅
- FastAPI 서버, MLflow 레지스트리의 champion 모델 로드
- 완료 기준: 레지스트리에서 모델을 바꾸면 협상 코드 수정 없이 예측이 바뀜
  - 달성: `lunch serve`가 champion 별칭을 주기적으로 확인해, 재시작 없이 새 모델을 읽습니다 (`test_service.py`).

## 6. 재학습 자동화 ✅
- Prefect flow (`lunch pipeline`): 새 데이터 확인 → challenger 학습 → 오프라인 관문 → 시스템 관문 → 승격
  - Airflow 대신 Prefect를 골랐습니다. 기존 함수에 데코레이터만 붙이면 되고 가볍습니다.
- 프롬프트 버전 관리(prompt_version), 시나리오 회귀 테스트 + GitLab CI (`.gitlab-ci.yml`)
- 완료 기준: 모델이 주기적으로 재학습되고, 더 나을 때만 교체됨
  - 달성 (sim): v4 승격 (MAE 0.427 vs champion 0.523, 시나리오 평균 만족도 3.49 vs 3.41). 새 데이터가 없으면 건너뜁니다.

## 7. 모니터링과 드리프트 ✅
- 예측 vs 실제 잔차, 입력 분포 감시 (Evidently) → 재학습 트리거
- 드리프트 주입 실험 (숨은 효용 함수 변경) → 감지·복구 과정을 그래프로
- 완료 기준: 드리프트 발생 → 감지 → 재학습 → 복구 기록
  - `lunch monitor check`: 최근 20일을 같은 모델의 앞 60일과 비교합니다. 오차가 1.25배를 넘거나, 잔차·별점 분포가 바뀌고 오차도 늘면 재학습합니다.
    Evidently HTML 리포트는 `data/reports/`, 수치는 MLflow `lunch-monitoring`에 남습니다.
  - 재학습 파이프라인은 감시를 먼저 돌리고, 드리프트면 새 데이터 양과 상관없이 재학습합니다 (관문은 그대로).
  - `lunch monitor experiment`: sim 400일, 120일째 첫 모델, 220일째 숨은 취향 교체, 20일마다 파이프라인
    → `data/reports/drift_experiment/` (그래프, log.json, 별도 MLflow)
  - 달성 (seed 3): 주입 후 오차 0.56 → 0.75, 4주 뒤 감지·승격, 2개월 뒤 0.6 수준으로 복구.
    주입 전에 한 번 잘못 울린 경보는 시스템 관문에서 걸러져 champion이 바뀌지 않았습니다.

### 7단계 이후 추가한 것
- **피처 기록**: 예측할 때 쓴 피처를 저장하고, 학습은 그 값으로 하며, 감시가 skew를 잽니다.
- **shadow 배포**: 관문 통과 → shadow → 실제 별점 30건 비교 → 승격
  - 재실험: 취향 변화 후 감지 → shadow → 실제 별점 83건 비교(0.758 vs 0.789)로 승격
- **Postgres + Alembic**: SQLite에서 Postgres 하나로 옮기고 스키마는 Alembic으로 관리
- **docker compose**: 앱·API·워커(Redis 큐)·예측 서비스·스케줄러·MLflow·Prefect·MinIO·Langfuse
- **LLMOps**: Langfuse 추적, `lunch eval` 고정 케이스 평가와 CI 관문
  - 설득 근거 대상 수정 후 규칙 대체율 25.5% → 0.6%, 협상 시간 95초 → 35초

## 8. 확장 (선택)
- docker compose → 쿠버네티스 (kind/minikube, Helm)
- 협업 필터링 취향 유사도를 LightGBM 피처로 추가 (하이브리드)
- 최근 데이터 가중 학습
