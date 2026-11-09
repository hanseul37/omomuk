import { defineConfig } from '@playwright/test'

// 화면 끝-끝 테스트: e2e/compose.yml로 운영과 따로 뜨는 스택(빈 DB·mock LLM, 127.0.0.1:8601)에 실제 브라우저로 붙는다.
// 먼저 이미지를 만들어 둔다: 저장소 루트에서 docker compose build api web
export default defineConfig({
  testDir: 'e2e',
  testMatch: '*.e2e.ts',
  workers: 1, // 테스트들이 같은 DB를 차례로 쓴다 (취향 저장 → 협상 → 별점)
  timeout: 60_000,
  globalSetup: './e2e/setup.ts',
  globalTeardown: './e2e/teardown.ts',
  use: { baseURL: 'http://127.0.0.1:8601', locale: 'ko-KR', viewport: { width: 1440, height: 900 }, trace: 'retain-on-failure' },
})
