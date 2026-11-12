import { expect, test, type Page } from '@playwright/test'

// 화면 → nginx → 앱 API → 큐 → 워커 → DB까지 실제로 거친다 (LLM만 mock, 로그인은 개발용).
// 순서대로 돈다: 초대 링크로 들어가기 → 취향 → 협상 → 별점 → 새 팀원.
test.describe.configure({ mode: 'serial' })

const kstToday = () => new Date(Date.now() + 9 * 3600_000).toISOString().slice(0, 10)
const tab = (page: Page, name: string) => page.getByRole('navigation', { name: '메뉴' }).getByRole('button', { name }).click()

async function login(page: Page, id: string, path = '/') {
  await page.goto(path)
  await page.getByLabel('개발용 로그인 (AUTH_DEV)').fill(id)
  await page.getByRole('button', { name: '들어가기' }).click()
}

test('로그인하지 않으면 카카오 로그인 화면', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('link', { name: /카카오로 시작하기/ })).toHaveAttribute('href', /\/api\/auth\/kakao\/login/)
})

test('초대 링크로 들어와 이름을 넣으면 그 팀 팀원이 되고, 오늘 탁자에 함께 앉는다', async ({ page }) => {
  await login(page, 'e2e-me', `/?join=${process.env.E2E_INVITE}`)
  await expect(page.getByRole('heading', { name: /에 들어가기/ })).toBeVisible()
  await expect(page.getByRole('button', { name: '수아' })).toHaveCount(0) // 남의 예전 프로필은 고를 수 없다
  await page.getByLabel('팀에서 쓸 이름').fill('새봄')
  await page.getByRole('button', { name: '이 팀으로 시작하기' }).click()
  await expect(page.getByRole('heading', { name: '내 프로필' })).toBeVisible() // 새 프로필은 취향부터 채운다
  await expect(page).not.toHaveURL(/join=/)
  await tab(page, '오늘')
  await expect(page.getByRole('img', { name: /협상, 참여 4명/ })).toBeVisible()
  await expect(page.getByRole('button', { name: /새봄.*로그아웃/ })).toBeVisible()
})

test('취향을 저장하면 다시 열어도 남아 있고, 탁자에 입력함으로 표시된다', async ({ page }) => {
  await login(page, 'e2e-me')
  await page.getByRole('button', { name: '국물', exact: true }).click()
  await page.getByLabel('한마디로 말해도 돼요').fill('해장하고 싶어요')
  await page.getByRole('button', { name: '저장', exact: true }).click()
  await expect(page.getByText('저장했어요.')).toBeVisible()
  await page.reload() // 세션 쿠키로 바로 들어온다
  await expect(page.getByRole('button', { name: '국물', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByLabel('한마디로 말해도 돼요')).toHaveValue('해장하고 싶어요')
  await expect(page.getByText('입력함')).toBeVisible()
})

test('지금 협상하면 라운드가 실시간으로 그려지고 식권이 나온다', async ({ page }) => {
  await login(page, 'e2e-me')
  await page.getByRole('button', { name: '기다리지 않고 지금 협상하기' }).click()
  await expect(page.getByText('1라운드', { exact: false }).first()).toBeVisible({ timeout: 30_000 })
  const ticket = page.locator('article')
  await expect(ticket.getByRole('heading', { level: 2 })).toBeVisible({ timeout: 45_000 })
  await expect(ticket.getByRole('img', { name: /합의|판정/ })).toBeVisible()
  await expect(ticket.getByText('여기가 안 되면')).toBeVisible()
  await page.reload() // 새로 열어도 오늘 결과로 남는다
  await expect(page.locator('article').getByRole('heading', { level: 2 })).toBeVisible()
  await expect(page.getByText('점심 정해짐')).toBeVisible()
})

test('점심 뒤에는 별점을 묻고, 남기면 더 묻지 않는다', async ({ page }) => {
  await page.clock.setFixedTime(new Date(`${kstToday()}T14:00:00+09:00`)) // 별점은 13시 이후에 묻는다
  await login(page, 'e2e-me')
  await page.getByRole('button', { name: /어땠어요/ }).click()
  await page.getByRole('radio', { name: '4점' }).click()
  await page.getByRole('button', { name: '별점 저장' }).click()
  await expect(page.getByText('별점을 저장했어요.')).toBeVisible()
  await page.reload()
  await expect(page.getByRole('button', { name: /어땠어요/ })).toHaveCount(0)
  await tab(page, '별점')
  await expect(page.getByText('남길 별점이 없어요')).toBeVisible()
})

test('새 팀원은 초대 링크에서 이름만 넣고 들어가 내 프로필을 채운다', async ({ page }) => {
  await login(page, 'e2e-new', `/?join=${process.env.E2E_INVITE}`)
  await page.getByLabel('팀에서 쓸 이름').fill('하늘')
  await page.getByRole('button', { name: '이 팀으로 시작하기' }).click()
  await expect(page.getByRole('heading', { name: '내 프로필' })).toBeVisible()
  await page.getByRole('radio', { name: /모험가/ }).click()
  await page.getByRole('button', { name: '저장', exact: true }).click()
  await expect(page.getByText('저장했어요.')).toBeVisible()
  await page.reload()
  await tab(page, '내 프로필')
  await expect(page.getByRole('radio', { name: /모험가/ })).toHaveAttribute('aria-checked', 'true')
  await page.getByRole('button', { name: /하늘.*로그아웃/ }).click()
  await expect(page.getByRole('link', { name: /카카오로 시작하기/ })).toBeVisible()
})

test('팀 설정에서 팀 이름을 바꾸면 위쪽에 바로 보이고, 새 초대 링크를 만들 수 있다', async ({ page }) => {
  await login(page, 'e2e-me')
  await tab(page, '팀 설정')
  await page.getByLabel('팀 이름').fill('점심연구팀')
  await page.getByLabel('회사 이름').fill('예시회사')
  await page.getByRole('button', { name: '저장', exact: true }).first().click()
  await expect(page.getByText('저장했어요.')).toBeVisible()
  await expect(page.getByText(/점심연구팀 ·/)).toBeVisible()
  const before = await page.getByLabel('초대 링크').inputValue()
  page.once('dialog', (d) => d.accept())
  await page.getByRole('button', { name: '새 링크 만들기' }).click()
  await expect(page.getByText('새 초대 링크를 만들었어요.')).toBeVisible()
  expect(await page.getByLabel('초대 링크').inputValue()).not.toBe(before)
})

test('팀을 나가면 팀 만들기 화면으로 돌아가고, 남은 팀원 목록에서 빠진다', async ({ page }) => {
  await login(page, 'e2e-new') // 앞에서 '하늘'로 들어온 계정
  await tab(page, '팀 설정')
  page.once('dialog', (d) => d.accept())
  await page.getByRole('button', { name: '팀 나가기' }).click()
  await expect(page.getByRole('heading', { name: '새 팀 만들기' })).toBeVisible()
  await page.context().clearCookies() // 다른 계정으로 다시 로그인
  await login(page, 'e2e-me')
  await tab(page, '팀 설정')
  await expect(page.getByText('하늘')).toHaveCount(0)
})
