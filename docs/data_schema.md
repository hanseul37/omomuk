# 데이터 스키마

Postgres를 씁니다. 스키마의 원본은 `src/lunch/storage/migrations`이고, 이 문서는 요약입니다.

## users
- id, name, negotiation_style (peacemaker | negotiator | stubborn), created_at

## profiles
- user_id, hard_constraints (json: 알레르기, 절대 안 먹는 것), preferences (json: 선호 카테고리·맛),
  private (json: 비공개 정보), updated_at

## restaurants
- id, name, category, walk_min, tags (json), is_active, address, place_url, closed_weekdays (json: 정기 휴무 요일, 0=월~6=일)
- 카카오 로컬 API로 가져옵니다 (id는 `k_<카카오 장소 id>`). **DB가 원본**입니다. `data/restaurants.json`은 빈 DB를 처음 채우는 초기값입니다.
- 매주 월요일 06:00 동기화(`restaurants-sync`)가 카카오 목록과 맞춥니다. 새 가게는 추가, 목록에서 사라진 가게는 지우지 않고 `is_active=0`(지난 별점·예측이 참조), 다시 나타나면 `is_active=1`, 이름·분류·거리 등은 갱신합니다. 태그는 직접 고쳤을 수 있어 기존 가게는 유지합니다.
- 한 번에 활성 가게의 10%가 넘게 사라지면 카카오 응답 이상으로 보고 반영하지 않습니다.
- 태그는 카테고리·가게 이름으로 자동 추정합니다 (`kakao.TAG_RULES`).
- **호불호 음식**(마라·내장·날것·양고기)에는 `호불호` 태그가 함께 붙습니다.
  - 프로필에서 좋아요면 선호 태그로, 싫어요면 하드 제약(never)으로 저장합니다. 모름이면 그런 식당의 예상 만족도가 -1입니다.
  - 마라탕에는 일반 국물·면 태그를 붙이지 않습니다.
  - 메뉴판에 호불호가 아닌 메뉴(예: 곱창집의 고기국밥)가 있으면 감점하지 않고, 싫어요여도 후보에 남깁니다. 알레르기는 예외 없이 거릅니다.
- **저녁 위주 식당**(카카오 분류 삼겹살·곱창·양꼬치·갈비·장어·오리·회, 이름에 숯불·화로·갈매기·포차 등)에는 `저녁` 태그를 붙입니다.
  점심 후보에서 빼지만, 메뉴판에 구이가 아닌 점심 메뉴(예: 점심특선 김치찌개)가 등록되면 다시 후보에 넣습니다.

## negotiations
- id, created_at, participants (json), context (json: 요일, 날씨),
  prompt_version, predictor_version, llm_models (json),
  status (running | agreed | decided | failed), result_restaurant_id,
  rounds, total_tokens, cost_usd, source (real | sim)

## daily_inputs: 출근 후 점심 전까지 입력하는 오늘의 취향
- date (로컬 YYYY-MM-DD), user_id, answers (json: 종류, 맛, 양, 피할 음식, 오늘 거리, 한마디), updated_at
- PK (date, user_id). 질문 목록은 `src/lunch/preferences.py`에 있습니다.

## daily_notes
- negotiation_id, user_id, note (오늘의 한마디)

## messages
- id, negotiation_id, round, agent (user_id | mediator), action, target_restaurant_id,
  score, reason, concession, raw (json), tokens_in, tokens_out, latency_ms, created_at
- attempts (LLM 시도 횟수, mock·규칙 발언은 비어 있음), fallback (규칙 발언으로 대체된 이유: format | api)

## predictions: 모든 예측을 기록
- id, negotiation_id, user_id, restaurant_id, predicted_score, model_version, created_at
- features (예측할 때 쓴 피처 JSON), feature_version (피처 목록 해시), role (serve: 협상에 쓴 점수 | shadow: 비교용 기록)

## feedback
- id, negotiation_id, user_id, satisfaction (1~5), menu_item_id (먹은 메뉴, 선택), source (real | sim), created_at

## menu_items: 팀원이 쌓는 메뉴판
카카오 API는 메뉴·가격을 주지 않아서, 팀원이 직접 쌓습니다.
- id, restaurant_id, name, price (원, 선택), tags (메뉴 이름으로 자동 추정), created_by, created_at
- (restaurant_id, name)은 하나뿐입니다. 같은 메뉴를 다시 넣으면 가격만 갱신합니다.
- 별점을 줄 때 "무엇을 드셨나요?"에서, 또는 별점 탭의 "아는 식당 메뉴 추가하기"에서 언제든 추가할 수 있습니다.
- 반영 방식
  - 점수는 식당 기본 태그와 메뉴별 태그 중 **가장 잘 맞는 한 끼**를 기준으로 계산합니다. 메뉴가 많다고 점수가 부풀지 않습니다.
  - 하드 제약(알레르기 등)과 피할 음식은 식당 기본 태그로만 거릅니다.
  - 가격은 메뉴 가격의 중간값을 화면에 보여 주고 ML 피처로도 씁니다.

## restaurant_changes: 식당 동기화 기록
- id, synced_at, restaurant_id, change (added | closed | reopened | updated), before (json), after (json)
- updated는 바뀐 칸만 before/after에 남깁니다. "이 가게가 언제 문 닫았나", "지난 동기화에서 뭐가 바뀌었나"를 여기서 봅니다.

## restaurant_closures: 그날 휴무 제보
카카오 API는 영업시간을 주지 않아서, 휴무는 팀원이 쌓습니다.
- restaurant_id, date (YYYY-MM-DD), reported_by, created_at. PK (restaurant_id, date)
- 협상 후보는 그날 제보가 있거나 정기 휴무 요일(`restaurants.closed_weekdays`)인 식당을 뺍니다.
- 화면: 오늘 결과 아래 "가 보니 문을 닫았어요", 별점 탭의 "아는 식당 메뉴·휴무 추가하기"에서 정기 휴무.

## concessions
- user_id, negotiation_id, points, created_at
