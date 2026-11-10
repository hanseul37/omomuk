import { execSync } from 'node:child_process'

const compose = 'docker compose -p lunch-e2e -f e2e/compose.yml'

export default function setup() {
  // 지난 실행이 남긴 데이터를 지우고 새로 띄운다 (테스트는 빈 DB에서 시작한다)
  execSync(`${compose} down -v --remove-orphans`, { stdio: 'inherit' })
  execSync(`${compose} up -d --wait`, { stdio: 'inherit' })
  // 샘플 팀원이 있는 기본 팀의 초대 코드 (테스트는 초대 링크로 들어간다)
  process.env.E2E_INVITE = execSync(
    `${compose} exec -T postgres psql -U lunch -d lunch -tAc "SELECT invite_code FROM teams WHERE id = 't_default'"`,
  ).toString().trim()
}
