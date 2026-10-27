# 데이터 스키마 (SQLite로 시작 → Postgres)

## users
- id, name, negotiation_style (peacemaker | negotiator | stubborn), created_at

## profiles
- user_id, hard_constraints (json: 알레르기, 절대 안 먹는 것), preferences (json: 선호 카테고리·맛),
  private (json: 비공개 정보), updated_at

## restaurants
- id, name, category, walk_min, tags (json), is_active, address, place_url
- 카카오 로컬 API로 가져온다 (`lunch import-restaurants`, id는 `k_<카카오 장소 id>`)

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

## feedback
- id, negotiation_id, user_id, satisfaction (1~5), source (real | sim), created_at

## concessions
- user_id, negotiation_id, points, created_at
