# 화면 (web)

React + TypeScript + Vite + Tailwind CSS. 앱 API(`server/api.py`)만 부릅니다.

```bash
npm install
npm run dev     # http://localhost:5173, /api는 로컬 앱 API(127.0.0.1:8700)로 넘어감
npm test        # 화면 계산·화면 조각 단위 테스트 (vitest, API는 가짜)
npm run e2e     # 끝-끝 테스트 (Playwright): 따로 뜨는 테스트 스택에 실제 브라우저로. 먼저 docker compose build api web
npm run build   # dist/
```

운영은 docker compose의 `web` 컨테이너입니다. Node로 빌드한 결과를 nginx가 내보내고, `/api/`는 안쪽의 앱 API로 넘깁니다(`nginx.conf`).

| 파일 | 내용 |
|---|---|
| `src/App.tsx` | 머리말과 위쪽 메뉴, 별점 알림 띠, 사람 고르기 |
| `src/screens.tsx` | 오늘(탁자·빠른 선택), 취향, 기록, 별점, 프로필 |
| `src/Negotiation.tsx` | 식권, 라운드 장면, 실시간 중계(SSE) |
| `src/lib.ts` | 탁자 현황, 선두, 이름 표시, 날짜·남은 시간 (팀 시간 KST) |
| `src/api.ts` | 앱 API 호출과 응답 타입 |
| `e2e/` | 끝-끝 테스트: `compose.yml`(빈 DB·mock LLM·샘플 팀 3명, 127.0.0.1:8601), `flows.e2e.ts` |

끝-끝 테스트는 화면 → nginx → 앱 API → 큐 → 워커 → DB를 실제로 거칩니다(LLM만 mock). 사람 고르기, 취향 저장, 지금 협상하기(실시간 중계·식권), 점심 뒤 별점, 새 프로필 다섯 흐름을 차례로 봅니다. 운영 스택·데이터와 따로 돌고, 끝나면 지웁니다(`E2E_KEEP=1`이면 남겨 둠).
