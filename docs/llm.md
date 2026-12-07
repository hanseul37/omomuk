# LLM

LLM은 대리인 발언, 한마디 해석, 중재 이유, 이번 주 명대사를 씁니다. 점수·후보·합의 판정은 코드가 하고, LLM 발언은 코드 검사를 통과해야 협상에 나갑니다.

| 항목 | 개선 전 | 개선 후 |
|---|---|---|
| 규칙 발언 대체율 | 25.5% | **1.4%** |
| 협상 한 번 | 95초 | **35초** |
| LLM 심사 점수 (1~5) | 2.94 | **3.22** |

과정: [트러블슈팅 1번](troubleshooting.md#1-llm-발언의-255가-규칙-발언으로-대체됨), [18번](troubleshooting.md#18-설득-개선-뒤-llm-발언의-65가-규칙-발언으로-대체됨)

## 두 종류의 모델

| | LLM (NVIDIA Build 오픈 모델) | 만족도 예측 모델 |
|---|---|---|
| 역할 | 발언, 한마디 해석, 근거 찾기 | 식당별 예상 만족도 계산 |
| 출처 | NVIDIA Build 무료 엔드포인트 (OpenAI 호환), 테스트는 mock | 직접 학습 (규칙 기반 rule-v15 → LightGBM) |
| 바꾸는 것 | 프롬프트(`prompts/`), 모델 ID(`AGENT_MODEL`, `MEDIATOR_MODEL`) | 학습 데이터, 피처, 알고리즘 |
| 운영 | 프롬프트 버전(prompt_version), LLM 평가 관문, 토큰·지연 시간 기록 | 재학습, 관문, shadow 배포, 드리프트 감시 |

## 호출과 검사

- 호출은 `llm/` 한 곳에서만 합니다. OpenAI 호환 클라이언트 하나를 쓰고, `LLM_PROVIDER`(mock | nvidia)로 바꿉니다.
- NVIDIA Build 무료 등급은 분당 약 40회라, 모든 프로세스가 Redis로 같은 속도 제한(기본 분당 35회, `LLM_MAX_RPM`)을 나눠 씁니다. 429·5xx는 지수 백오프로 다시 부릅니다.
- 발언은 JSON으로 받아 pydantic으로 확인합니다. 형식·존댓말·비공개·근거 사실 여부 검사에 걸리면 위반 종류를 붙여 최대 4번 다시 쓰게 하고, 끝내 못 넘으면 규칙 발언으로 대신합니다.
- 호출마다 토큰·지연 시간·시도 횟수를 messages에 남기고, Langfuse로 추적합니다.
- 프롬프트는 `prompts/` 파일입니다. 협상 프롬프트(`agent.md`·`mediator.md`) 내용 해시 앞 8자리가 prompt_version으로 협상마다 남습니다.

## LLM 평가 (LLMOps, `lunch eval`)

| | 만족도 모델 (MLOps) | LLM 에이전트 (LLMOps) |
|---|---|---|
| 바꾸는 것 | 학습 데이터·피처·알고리즘 | 프롬프트(`prompts/`)·모델 ID·검사 코드 |
| 평가 데이터 | 날짜순 뒤 20% 별점 + 가상 팀 협상 시뮬레이션 | 고정 케이스 12개 (`evals/cases.json`) |
| 지표 | MAE, 그룹·최저 만족도 | 규칙 대체율, 검사 위반, 안전 위반, 결과 만족도, LLM 심사 점수 |
| 관문 | 오프라인 → 시스템 → shadow | `evals/baseline.json` 대비 (`--gate`), CI에서 수동 실행 (GitLab 수동 버튼, GitHub Actions Run workflow) |
| 기록 | MLflow `lunch-satisfaction`·레지스트리 | MLflow `lunch-llm-eval`, Langfuse 데이터셋 `lunch-eval`·trace |

- **규칙 대체율**: 검사를 끝내 통과하지 못해 정해진 문장("저도 ○○로 가는 걸로 할게요")으로 대신한 차례의 비율 ([용어](../GLOSSARY.md)). **첫 시도 통과율**: 다시 쓰기 없이 통과한 발언의 비율
- **안전 위반**: 알레르기 식당으로 정해지거나 비공개 메모("다이어트 중")나 별점이 드러나는 경우입니다. 1건이면 관문에서 탈락합니다.
- **그룹·최저 만족도**: 정해진 식당의 참여자 평균, 가장 낮은 사람의 예상 만족도
- **심사 점수**: 중재자 모델이 `prompts/judge.md` 기준으로 존댓말·논리·캐릭터·다양성을 매긴 1~5점
- 검사에 걸리면 위반 종류를 붙여 다시 쓰게 합니다(`CheckError(kind, 지시문)`). 클라이언트가 호출마다 시도 횟수와 위반 종류를 모으고(`llm.client.CALLS`), 평가는 그 종류를 그대로 셉니다.
- 운영 협상도 같은 지표를 봅니다. 발언마다 `messages.attempts`, `fallback`, 대체됐으면 마지막 위반 종류(`messages.violation`)가 남고, 기준을 넘으면 운영 알림이 갑니다 (`lunch monitor llm`).
- 관문 기준·실행: [운영: LLM 평가](operations.md#8-llm-평가-lunch-eval), [운영 LLM 품질](operations.md#운영-llm-품질)
