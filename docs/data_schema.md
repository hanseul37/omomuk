# 데이터 스키마 (Postgres, 원본은 src/lunch/storage/migrations)

## users
- id, name, negotiation_style (peacemaker | negotiator | stubborn), created_at

## profiles
- user_id, hard_constraints (json: 알레르기, 절대 안 먹는 것), preferences (json: 선호 카테고리·맛),
  private (json: 비공개 정보), updated_at

## restaurants
- id, name, category, walk_min, tags (json), is_active, address, place_url
- 카카오 로컬 API로 가져온다 (`lunch import-restaurants`, id는 `k_<카카오 장소 id>`)
- 태그는 카테고리·가게 이름으로 자동 추정 (`kakao.TAG_RULES`). 호불호 음식(마라·내장·날것·양고기)에는 `호불호` 태그가 함께 붙는다.
  프로필에서 좋아요면 선호 태그, 싫어요면 하드 제약(never)으로 저장. 모름이면 그런 식당은 예상 만족도 -1. 마라탕은 일반 국물·면 태그를 붙이지 않는다.
  메뉴판에 호불호가 아닌 메뉴(예: 곱창집의 고기국밥)가 있으면 감점하지 않고, 싫어요여도 후보에 남는다 (알레르기는 예외 없음)
- 저녁 위주 식당(카카오 분류 삼겹살·곱창·양꼬치·갈비·장어·오리·회, 이름의 숯불·화로·갈매기·포차 등)은 `저녁` 태그.
  점심 후보에서 빼고, 메뉴판에 구이가 아닌 점심 메뉴(예: 점심특선 김치찌개)가 등록되면 다시 후보가 된다

## negotiations
- id, created_at, participants (json), context (json: 요일, 날씨),
  prompt_version, predictor_version, llm_models (json),
  status (running | agreed | decided | failed), result_restaurant_id,
  rounds, total_tokens, cost_usd, source (real | sim)

## daily_inputs  ← 출근 후 점심 전까지 입력하는 오늘의 취향
- date (로컬 YYYY-MM-DD), user_id, answers (json: 종류, 맛, 양, 피할 음식, 오늘 거리, 한마디), updated_at
- PK (date, user_id). 질문 목록은 src/lunch/preferences.py

## daily_notes
- negotiation_id, user_id, note (오늘의 한마디)

## messages
- id, negotiation_id, round, agent (user_id | mediator), action, target_restaurant_id,
  score, reason, concession, raw (json), tokens_in, tokens_out, latency_ms, created_at

## predictions  ← 처음부터 반드시 기록
- id, negotiation_id, user_id, restaurant_id, predicted_score, model_version, created_at
- features (예측할 때 쓴 피처 JSON), feature_version (피처 목록 해시), role (serve: 협상에 쓴 점수 | shadow: 비교용 기록)

## feedback
- id, negotiation_id, user_id, satisfaction (1~5), menu_item_id (먹은 메뉴, 선택), source (real | sim), created_at

## menu_items  ← 팀원이 쌓는 메뉴판 (카카오는 메뉴·가격을 주지 않는다)
- id, restaurant_id, name, price (원, 선택), tags (메뉴 이름으로 자동 추정), created_by, created_at
- (restaurant_id, name)은 하나. 같은 메뉴를 다시 넣으면 가격만 갱신
- 만족도 입력 때 "무엇을 드셨나요?"로, 또는 만족도 탭의 "아는 식당 메뉴 추가하기"로 언제든 추가
- 반영: 점수는 식당 기본 태그와 메뉴별 태그 중 **가장 잘 맞는 한 끼** 기준 (메뉴가 많다고 점수가 부풀지 않게).
  하드 제약(알레르기 등)과 피할 음식은 식당 기본 태그로만 거른다. 가격은 메뉴 가격 중간값을 표시·ML 피처로 쓴다

## concessions
- user_id, negotiation_id, points, created_at
