/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 개발: npm run dev → /api 요청을 로컬 앱 API(lunch api, 8700)로 넘긴다. 운영은 nginx가 같은 일을 한다.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: { '/api': { target: 'http://127.0.0.1:8700', rewrite: (p) => p.replace(/^\/api/, '') } },
  },
  test: { environment: 'node', include: ['src/**/*.test.{ts,tsx}'] }, // e2e/는 Playwright가 돌린다
})
