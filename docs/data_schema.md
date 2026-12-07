# 데이터 스키마

Postgres를 씁니다. 원본은 `server/storage/migrations`이고, 이 문서는 요약입니다.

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
id (`t_<무작위>`, 여러 팀 이전 데이터는 `t_default`), name, company, address, lng, lat (회사 좌표), radius_m (식당 찾는 반경, 기본 800m), invite_code, notify_url (팀 설정에서 등록한 Teams 웹훅), created_at
- invite_code는 초대 링크 `/?join=<코드>`입니다. 팀 설정에서 새로 만들면 예전 링크는 막힙니다.
- 팀을 만들면 회사 주소를 카카오 주소 검색으로 좌표로 바꾸고, 주변 식당으로 team_restaurants를 채웁니다.

## users
id, name, negotiation_style, team_id, kakao_id (`kakao:<번호>`), left_at, created_at
- negotiation_style(peacemaker 양보형 | negotiator 절충형 | stubborn 고집형)은 물러서는 허용 폭을 정합니다. 프로필에 캐릭터가 있으면 캐릭터가 정합니다 ([협상 프로토콜](negotiation_protocol.md#규칙)).
- 한 사람은 한 팀, 카카오 계정 하나는 프로필 하나입니다. 비밀번호·이메일은 저장하지 않습니다.
- 초대 링크로 들어오면 늘 새 프로필을 만듭니다. kakao_id가 빈 예전 프로필(데모 팀원)은 누구도 가져갈 수 없습니다.
- 나가면 left_at을 적고 kakao_id를 비웁니다. 행은 남아 지난 협상·별점이 학습에 쓰이고, 팀원 목록·11시 협상에서만 빠집니다. 그 계정은 다른 팀에 들어갈 수 있습니다.

## profiles
user_id, hard_constraints (json: 알레르기, 절대 안 먹는 것), preferences (json: 선호 카테고리·맛), private (json: 비공개 정보), updated_at

## restaurants: 식당 자체 정보 (팀 공용)
id (`k_<카카오 장소 id>`), name, category, tags (json), address, place_url, dishes (json: 이름에서 찾은 대표 메뉴), closed_weekdays (json: 정기 휴무, 0=월~6=일)
- 카카오 로컬 API로 가져오고, **DB가 원본**입니다. 새 팀은 만들 때 회사 근처를 가져옵니다.
- `data/restaurants.json`(개발 PC에만 있음)은 빈 DB의 기본 팀 초기값입니다. 이미지에는 없고, 파일이 없으면 시뮬레이션 DB는 앱 DB의 기본 팀 식당을 복사합니다.
- 팀마다 다른 값(걷는 시간, 동네 목록 포함 여부)은 team_restaurants에 둡니다. 두 팀에 같은 카카오 장소가 겹치면 이 행과 메뉴판을 같이 씁니다.
- 카카오는 영업시간을 주지 않습니다. closed_weekdays는 팀원이 별점 탭 "아는 식당 메뉴·휴무 추가하기"에서 넣고, 그 요일엔 후보에서 빠집니다.
- 동기화(월요일 06:00 `restaurants-sync`): 새 가게는 추가하고, 사라진 가게는 지우지 않고 그 팀에서 `is_active=0`(지난 별점·예측이 참조), 다시 나타나면 `is_active=1`로 하고, 이름·분류·거리 등은 갱신합니다. 기존 가게 태그는 직접 고쳤을 수 있어 유지합니다.
- 한 번에 그 팀 활성 가게의 10%가 넘게 사라지면 카카오 응답 이상으로 보고 반영하지 않습니다.

## team_restaurants: 팀에서 본 식당
team_id, restaurant_id, walk_min (그 팀 회사에서 걷는 시간), is_active (그 팀 동네 목록에 있는지). PK (team_id, restaurant_id)
- 후보 거르기, 규칙 점수(실속파의 가까운 곳 선호), 학습 피처 `walk_min`은 협상한 팀의 값을 씁니다.
- 태그는 카테고리·가게 이름으로 자동 추정합니다(`kakao.TAG_RULES`).
- **호불호 음식**(마라·내장·날것·양고기)에는 `호불호` 태그가 붙습니다.
  - 프로필에서 좋아요는 선호 태그, 싫어요는 하드 제약(never)입니다. 모름이면 그런 식당의 예상 만족도가 -1입니다.
  - 마라탕에는 일반 국물·면 태그를 붙이지 않습니다.
  - 메뉴판에 호불호가 아닌 메뉴(예: 곱창집의 고기국밥)가 있으면 감점하지 않고, 싫어요여도 후보에 남깁니다. 알레르기는 예외 없이 거릅니다.
- **저녁 위주 식당**(카카오 분류 삼겹살·곱창·양꼬치·갈비·장어·오리·회, 이름에 숯불·화로·갈매기·포차 등)은 `저녁` 태그로 점심 후보에서 뺍니다. 메뉴판에 구이가 아닌 점심 메뉴(예: 점심특선 김치찌개)가 등록되면 다시 넣습니다.

## negotiations
id, team_id, created_at, participants (json, 모두 같은 팀), context (json: 날짜, 요일, 날씨(시뮬레이터·CLI 지정 시), 팀, 테스트 협상이면 `test: true`), prompt_version, predictor_version, llm_models (json), status (running | agreed | decided | failed), result_restaurant_id, rounds, total_tokens, cost_usd, source (real | sim)

## daily_inputs: 출근 후 점심 전까지 입력하는 오늘의 취향
date (팀 시간 KST, YYYY-MM-DD), user_id, answers (json: 종류·맛과 그 정도, 양, 피할 음식과 정도, 오늘 거리, 오늘 캐릭터, 한마디), updated_at. PK (date, user_id). 질문 목록은 `server/preferences.py`에 있습니다.

## daily_notes
negotiation_id, user_id, note (오늘의 한마디)

## messages
id, negotiation_id, round, agent (user_id | mediator), action, target_restaurant_id, score, reason, concession, raw (json), tokens_in, tokens_out, latency_ms, created_at,
attempts (LLM 시도 횟수. format 대체는 5, api 대체는 0, mock은 비어 있음), fallback (규칙 발언 대체 이유: format | api), violation (format 대체 때 마지막 위반 종류: repeat, stock 등)

## predictions: 모든 예측을 기록
id, negotiation_id, user_id, restaurant_id, predicted_score, model_version, features (예측에 쓴 피처 JSON), feature_version (피처 목록 해시), role (serve: 협상에 쓴 점수 | shadow: 비교용), created_at
- 참여자 × 후보(9곳)마다 한 행입니다. 5명이면 serve 45행, shadow 모델이 있으면 shadow 45행이 더 남습니다.
- 별점(feedback)을 같은 협상·사람의 결과 식당 행과 이어 붙여 예측 정확도를 잽니다.
- messages·predictions·concessions·whispers는 negotiation_id에 인덱스가 있습니다.

## feedback
id, negotiation_id, user_id, satisfaction (1~5), menu_item_id (먹은 메뉴, 선택), source (real | sim), created_at
- (negotiation_id, user_id)마다 하나입니다. 다시 저장하면 덮어씁니다.

## menu_items: 팀원이 쌓는 메뉴판
id, restaurant_id, name, price (원, 선택), tags (메뉴 이름으로 자동 추정), created_by, created_at
- 카카오가 메뉴·가격을 주지 않아 팀원이 별점의 "무엇을 드셨나요?"나 별점 탭 "아는 식당 메뉴 추가하기"에서 쌓습니다.
- (restaurant_id, name)마다 하나입니다. 같은 메뉴를 다시 넣으면 가격만 갱신합니다. 식당을 같이 쓰는 팀은 메뉴판도 같이 봅니다.
- 점수는 식당 기본 태그와 메뉴별 태그 중 **가장 잘 맞는 한 끼** 기준입니다. 메뉴가 많다고 부풀지 않습니다.
- 하드 제약(알레르기 등)과 피할 음식은 식당 기본 태그로만 거릅니다.
- 메뉴 가격의 중간값을 화면에 보여 주고 ML 피처로 씁니다.

## restaurant_changes: 식당 동기화 기록
id, team_id, synced_at, restaurant_id, change (added | closed | reopened | updated), before (json), after (json)
- updated는 바뀐 칸만 남깁니다. 문 닫은 시각, 지난 동기화의 변경을 여기서 찾습니다.

## concessions
user_id, negotiation_id, points, created_at

## weekly_quotes: 이번 주 명대사
team_id, week (그 주 월요일), negotiation_id, agent, reason (발언), why (LLM이 고른 이유), created_at. (team_id, week)마다 하나
- 금요일 14:00 예약이 그 주 실제 협상 발언 중 하나를 고릅니다. 팀 기록 화면에 보입니다.

## whispers: 협상 중 귓속말
id, negotiation_id, user_id, kind (concede | hold | text), text (글일 때, 100자), used_round (반영한 라운드, 아직이면 NULL), created_at
- 협상은 기다리지 않고 그 사람의 다음 차례에 한 번 반영합니다. 개입한 협상과 안 한 협상을 비교하는 데 씁니다.
