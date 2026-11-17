# 데이터 스키마

Postgres를 씁니다. 스키마의 원본은 `server/storage/migrations`이고, 이 문서는 요약입니다.

## 한눈에 보기

```mermaid
erDiagram
    teams ||--o{ users : "팀원"
    teams ||--o{ team_restaurants : "동네 식당"
    restaurants ||--o{ team_restaurants : ""
    restaurants ||--o{ menu_items : "메뉴판"
    users ||--|| profiles : "취향·제약"
    users ||--o{ daily_inputs : "오늘의 취향"
    teams ||--o{ negotiations : "하루 한 번"
    negotiations ||--o{ messages : "발언"
    negotiations ||--o{ predictions : "참여자 × 후보 점수"
    negotiations ||--o{ feedback : "점심 뒤 별점"
    negotiations ||--o{ concessions : "양보 포인트"
    negotiations ||--o{ whispers : "귓속말"
    negotiations ||--o{ daily_notes : "한마디"
    teams ||--o{ weekly_quotes : "이번 주 명대사"
    teams ||--o{ restaurant_changes : "동기화 기록"
```

| 묶음 | 테이블 | 쓰는 곳 |
|---|---|---|
| 팀·사람 | teams, users, profiles, daily_inputs | 로그인, 팀 설정, 오늘의 취향 |
| 식당 | restaurants, team_restaurants, menu_items, restaurant_changes | 후보 거르기, 메뉴 근거 확인, 주간 동기화 |
| 협상 | negotiations, messages, whispers, concessions, daily_notes | 협상 진행·중계, 귓속말, 양보 포인트 |
| 학습 | predictions, feedback | 재학습(예측과 별점을 이어 붙임), 드리프트 감시, 최근 방문 감점 |
| 팀 기록 | weekly_quotes | 이번 주 명대사 |

## teams: 서비스를 쓰는 팀
- id (`t_<무작위>`, 여러 팀 이전 데이터는 `t_default`), name, company, address, lng, lat (회사 좌표), radius_m (식당을 찾는 반경, 기본 800m),
  invite_code (초대 링크 `/?join=<코드>`, 팀 설정에서 새로 만들면 예전 링크는 막힘), notify_url (팀 Teams 알림 웹훅, 팀 설정에서 등록), created_at
- 팀을 만들면 회사 주소를 카카오 주소 검색으로 좌표로 바꾸고, 그 주변 식당을 가져와 team_restaurants를 채웁니다.

## users
- id, name, negotiation_style (peacemaker 양보형 | negotiator 절충형 | stubborn 고집형), created_at
- team_id (한 사람은 한 팀), kakao_id (카카오 회원 번호 `kakao:<번호>`, 로그인 연결. 비밀번호·이메일은 저장하지 않음)
- left_at (팀을 나간·내보내진 시각). 사람은 지우지 않아 지난 협상·별점이 학습 데이터로 남고, 팀원 목록·11시 협상에서만 빠집니다. 나갈 때 kakao_id를 비워 그 계정이 다른 팀에 들어갈 수 있습니다.
- 카카오 계정 하나는 프로필 하나(팀 하나)입니다. 초대 링크로 들어오면 늘 새 프로필을 만들고, kakao_id가 빈 예전 프로필(데모 팀원)은 누구도 가져갈 수 없습니다.
- negotiation_style은 얼마나 쉽게 물러서는지(허용 폭)를 정합니다. 프로필에 캐릭터가 있으면 캐릭터에서 정해집니다 ([협상 프로토콜](negotiation_protocol.md#규칙)).

## profiles
- user_id, hard_constraints (json: 알레르기, 절대 안 먹는 것), preferences (json: 선호 카테고리·맛),
  private (json: 비공개 정보), updated_at

## restaurants: 식당 자체 정보 (팀이 같이 씀)
- id, name, category, tags (json), address, place_url, dishes (json: 이름에서 찾은 대표 메뉴), closed_weekdays (json: 정기 휴무 요일, 0=월~6=일)
- 회사 위치에 따라 다른 값(걷는 시간, 그 동네 목록에 있는지)은 team_restaurants에 있습니다.
  두 팀이 가까워 같은 가게(같은 카카오 장소 id)가 겹치면 이 행 하나와 메뉴판을 같이 씁니다.
- 카카오 API는 영업시간을 주지 않아서 정기 휴무 요일은 팀원이 별점 탭의 "아는 식당 메뉴·휴무 추가하기"에서 넣습니다. 그 요일에는 협상 후보에서 빠집니다.
- 카카오 로컬 API로 가져옵니다 (id는 `k_<카카오 장소 id>`). **DB가 원본**입니다. 새 팀은 만들 때 회사 주소 근처를 가져오고,
  `data/restaurants.json`(개발 PC에만 있을 때)은 빈 DB의 기본 팀을 처음 채우는 초기값입니다. 이미지에는 넣지 않고, 파일이 없으면 시뮬레이션 DB는 앱 DB의 기본 팀 식당을 복사합니다.
- 매주 월요일 06:00 동기화(`restaurants-sync`)가 팀마다 회사 근처 카카오 목록과 맞춥니다. 새 가게는 추가, 목록에서 사라진 가게는 지우지 않고 그 팀에서 `is_active=0`(지난 별점·예측이 참조), 다시 나타나면 `is_active=1`, 이름·분류·거리 등은 갱신합니다. 태그는 직접 고쳤을 수 있어 기존 가게는 유지합니다.
- 한 번에 그 팀 활성 가게의 10%가 넘게 사라지면 카카오 응답 이상으로 보고 반영하지 않습니다.

## team_restaurants: 팀에서 본 식당
- team_id, restaurant_id, walk_min (그 팀 회사에서 걷는 시간), is_active (그 팀 동네 목록에 있는지). PK (team_id, restaurant_id)
- 후보 거르기, 규칙 점수(실속파의 가까운 곳 선호), 학습 피처 `walk_min`은 모두 협상한 팀의 값을 씁니다.
- 태그는 카테고리·가게 이름으로 자동 추정합니다 (`kakao.TAG_RULES`).
- **호불호 음식**(마라·내장·날것·양고기)에는 `호불호` 태그가 함께 붙습니다.
  - 프로필에서 좋아요면 선호 태그로, 싫어요면 하드 제약(never)으로 저장합니다. 모름이면 그런 식당의 예상 만족도가 -1입니다.
  - 마라탕에는 일반 국물·면 태그를 붙이지 않습니다.
  - 메뉴판에 호불호가 아닌 메뉴(예: 곱창집의 고기국밥)가 있으면 감점하지 않고, 싫어요여도 후보에 남깁니다. 알레르기는 예외 없이 거릅니다.
- **저녁 위주 식당**(카카오 분류 삼겹살·곱창·양꼬치·갈비·장어·오리·회, 이름에 숯불·화로·갈매기·포차 등)에는 `저녁` 태그를 붙입니다.
  점심 후보에서 빼지만, 메뉴판에 구이가 아닌 점심 메뉴(예: 점심특선 김치찌개)가 등록되면 다시 후보에 넣습니다.

## negotiations
- id, team_id, created_at, participants (json, 모두 같은 팀), context (json: 날짜, 요일, 날씨, 팀, 화면의 테스트 협상이면 `test: true`),
  prompt_version, predictor_version, llm_models (json),
  status (running | agreed | decided | failed), result_restaurant_id,
  rounds, total_tokens, cost_usd, source (real | sim)

## daily_inputs: 출근 후 점심 전까지 입력하는 오늘의 취향
- date (팀 시간 KST 기준 YYYY-MM-DD), user_id, answers (json: 종류, 맛, 양, 피할 음식, 오늘 거리, 한마디), updated_at
- PK (date, user_id). 질문 목록은 `server/preferences.py`에 있습니다.

## daily_notes
- negotiation_id, user_id, note (오늘의 한마디)

## messages
- id, negotiation_id, round, agent (user_id | mediator), action, target_restaurant_id,
  score, reason, concession, raw (json), tokens_in, tokens_out, latency_ms, created_at
- attempts (LLM 시도 횟수, mock·규칙 발언은 비어 있음), fallback (규칙 발언으로 대체된 이유: format | api),
  violation (format으로 대체됐을 때 마지막에 걸린 위반 종류: repeat, stock 등)

## predictions: 모든 예측을 기록
- id, negotiation_id, user_id, restaurant_id, predicted_score, model_version, created_at
- features (예측할 때 쓴 피처 JSON), feature_version (피처 목록 해시), role (serve: 협상에 쓴 점수 | shadow: 비교용 기록)
- 한 협상에서 참여자 × 후보(9곳)마다 한 행입니다. 5명이면 serve 45행, shadow 모델이 있으면 shadow 45행이 더 남습니다.
  점심 뒤 별점(feedback)을 같은 협상·사람의 결과 식당 행과 이어 붙여 예측이 얼마나 맞았는지 잽니다.
- messages·predictions·concessions는 negotiation_id에 인덱스가 있습니다 (협상 하나의 발언·예측을 바로 찾는다).

## feedback
- id, negotiation_id, user_id, satisfaction (1~5), menu_item_id (먹은 메뉴, 선택), source (real | sim), created_at
- (negotiation_id, user_id)는 하나뿐입니다. 다시 저장하면 덮어씁니다.

## menu_items: 팀원이 쌓는 메뉴판
카카오 API는 메뉴·가격을 주지 않아서, 팀원이 직접 쌓습니다.
- id, restaurant_id, name, price (원, 선택), tags (메뉴 이름으로 자동 추정), created_by, created_at
- (restaurant_id, name)은 하나뿐입니다. 같은 메뉴를 다시 넣으면 가격만 갱신합니다. 식당을 같이 쓰는 팀은 메뉴판도 같이 봅니다.
- 별점을 줄 때 "무엇을 드셨나요?"에서, 또는 별점 탭의 "아는 식당 메뉴 추가하기"에서 언제든 추가할 수 있습니다.
- 반영 방식
  - 점수는 식당 기본 태그와 메뉴별 태그 중 **가장 잘 맞는 한 끼**를 기준으로 계산합니다. 메뉴가 많다고 점수가 부풀지 않습니다.
  - 하드 제약(알레르기 등)과 피할 음식은 식당 기본 태그로만 거릅니다.
  - 가격은 메뉴 가격의 중간값을 화면에 보여 주고 ML 피처로도 씁니다.

## restaurant_changes: 식당 동기화 기록
- id, team_id, synced_at, restaurant_id, change (added | closed | reopened | updated), before (json), after (json)
- updated는 바뀐 칸만 before/after에 남깁니다. "이 가게가 언제 문 닫았나", "지난 동기화에서 뭐가 바뀌었나"를 여기서 봅니다.

## concessions
- user_id, negotiation_id, points, created_at

## weekly_quotes: 이번 주 명대사
- team_id, week (그 주 월요일 날짜), negotiation_id, agent, reason (발언), why (LLM이 고른 이유), created_at. (team_id, week)마다 하나
- 금요일 14:00 예약이 그 주 실제 협상 발언 중 하나를 고릅니다. 팀 기록 화면에 보입니다.

## whispers: 협상 중 귓속말
- id, negotiation_id, user_id, kind (concede | hold | text), text (글일 때, 100자), used_round (반영한 라운드, 아직이면 NULL), created_at
- 협상은 기다리지 않고 다음 그 사람 차례에 한 번 반영합니다. 개입한 협상과 안 한 협상을 비교할 때 씁니다.
