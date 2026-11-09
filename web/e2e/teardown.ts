import { execSync } from 'node:child_process'

export default function teardown() {
  if (process.env.E2E_KEEP) return // 실패를 들여다볼 때: E2E_KEEP=1 npm run e2e 후 http://127.0.0.1:8601
  execSync('docker compose -p lunch-e2e -f e2e/compose.yml down -v', { stdio: 'inherit' })
}
