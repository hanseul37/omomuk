import { execSync } from 'node:child_process'

const compose = 'docker compose -p lunch-e2e -f e2e/compose.yml'

export default function setup() {
  // 지난 실행이 남긴 데이터를 지우고 새로 띄운다 (테스트는 빈 DB에서 시작한다)
  execSync(`${compose} down -v --remove-orphans`, { stdio: 'inherit' })
  execSync(`${compose} up -d --wait`, { stdio: 'inherit' })
}
