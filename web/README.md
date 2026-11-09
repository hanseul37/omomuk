# 화면 (web)

React + TypeScript + Vite + Tailwind CSS. 앱 API(`src/lunch/api.py`)만 부릅니다.

```bash
npm install
npm run dev     # http://localhost:5173, /api는 로컬 앱 API(127.0.0.1:8700)로 넘어감
npm test        # 화면 계산(탁자 현황·이름 표시·날짜) 단위 테스트
npm run build   # dist/
```

운영은 docker compose의 `web` 컨테이너입니다. Node로 빌드한 결과를 nginx가 내보내고, `/api/`는 안쪽의 앱 API로 넘깁니다(`nginx.conf`).

| 파일 | 내용 |
|---|---|
| `src/App.tsx` | 머리말, 별점 알림 띠, 아래 탭바, 사람 고르기 |
| `src/screens.tsx` | 오늘(탁자·빠른 선택), 취향, 기록, 별점, 프로필 |
| `src/Negotiation.tsx` | 식권, 라운드 장면, 실시간 중계(SSE) |
| `src/lib.ts` | 탁자 현황, 선두, 이름 표시, 날짜·남은 시간 (팀 시간 KST) |
| `src/api.ts` | 앱 API 호출과 응답 타입 |
