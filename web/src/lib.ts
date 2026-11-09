// 화면 계산 (src/lunch/ui/components.py에서 옮김): 탁자 현황, 이름 굵게, 날짜·시간
import type { Action, Message } from './api'

export const AVATARS = ['🐯', '🐰', '🐻', '🦊', '🐼', '🐨', '🐸', '🐧']
export const SEALS: Record<Action, [string, 'idea' | 'yes' | 'no' | 'rule']> = {
  propose: ['제안', 'idea'], counter_propose: ['절충', 'idea'], support: ['찬성', 'yes'], concede: ['양보', 'yes'],
  object: ['반대', 'no'], veto: ['거부', 'no'], decide: ['판정', 'rule'],
}
const BACKS: Action[] = ['propose', 'support', 'counter_propose', 'concede']
export const STATUS: Record<string, string> = { agreed: '전원 합의', decided: '중재자 판정', failed: '중간에 멈춤' }
const KST_MS = 9 * 3600_000 // 팀 시간 (서버 시계는 UTC)

export const avatar = (agent: string, order: string[]) =>
  agent === 'mediator' ? '⚖️' : AVATARS[Math.max(0, order.indexOf(agent)) % AVATARS.length]

/** 사람마다 가장 최근 입장으로 (지지 많은 순 식당, 식당별 지지자, 식당별 반대 수). */
export function standings(msgs: Message[], shortlist: string[]) {
  const latest = new Map<string, Message>()
  for (const m of msgs) if (m.agent !== 'mediator') latest.set(m.agent, m)
  const pool = [...new Set([...shortlist, ...[...latest.values()].map((m) => m.target_restaurant_id)])]
  const backers: Record<string, string[]> = {}
  const against: Record<string, number> = {}
  for (const r of pool) {
    backers[r] = [...latest].filter(([, m]) => m.target_restaurant_id === r && BACKS.includes(m.action)).map(([a]) => a)
    against[r] = [...latest.values()].filter((m) => m.target_restaurant_id === r && ['object', 'veto'].includes(m.action)).length
  }
  pool.sort((a, b) => backers[b].length - backers[a].length || against[a] - against[b])
  return { pool, backers, against }
}

/** 지지가 가장 많은 곳. 1위가 동점이면 아직 선두가 없다. */
export function leaderOf(pool: string[], backers: Record<string, string[]>): string | null {
  if (!pool.length || !backers[pool[0]].length) return null
  if (pool.length > 1 && backers[pool[1]].length === backers[pool[0]].length) return null
  return pool[0]
}

/** '싸움의고수 문정법조타운점' → '싸움의고수' (지점 이름을 뺀다). */
export function shortName(name: string): string {
  const w = name.split(' ')
  return w.length > 1 && w[w.length - 1].endsWith('점') ? w.slice(0, -1).join(' ') : name
}

export type Piece = { text: string; kind?: 'place' | 'person' }

/** 발언을 조각으로: 가게 이름(전체·지점 뺀 이름)과 사람 이름(님 포함)을 표시. 긴 이름부터 한 번에 찾아 겹치지 않게. */
export function markNames(text: string, people: string[], places: string[]): Piece[] {
  const kinds = new Map<string, 'place' | 'person'>()
  for (const p of places) for (const n of [p, shortName(p)]) if (n.length >= 2) kinds.set(n, 'place')
  for (const n of people) if (n.length >= 2 && !kinds.has(n)) kinds.set(n, 'person')
  if (!kinds.size) return [{ text }]
  const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const keys = [...kinds.keys()].sort((a, b) => b.length - a.length)
  const re = new RegExp(keys.map((k) => esc(k) + (kinds.get(k) === 'person' ? '(?:님)?' : '')).join('|'), 'g')
  const out: Piece[] = []
  let at = 0
  for (const m of text.matchAll(re)) {
    if (m.index! > at) out.push({ text: text.slice(at, m.index) })
    out.push({ text: m[0], kind: kinds.get(m[0]) ?? kinds.get(m[0].replace(/님$/, '')) })
    at = m.index! + m[0].length
  }
  if (at < text.length) out.push({ text: text.slice(at) })
  return out
}

export function dayLabel(day: string): string {
  const [y, m, d] = day.slice(0, 10).split('-').map(Number)
  const wd = '일월화수목금토'[new Date(Date.UTC(y, m - 1, d)).getUTCDay()]
  return `${m}월 ${d}일 ${wd}요일`
}

/** 협상 시각까지 남은 시간. 지났으면 '곧 시작해요'. */
export function untilRun(runAt: string, now = new Date()): string {
  const kst = new Date(now.getTime() + KST_MS)
  const [h, mi] = runAt.split(':').map(Number)
  const left = Math.floor((h * 60 + mi) - (kst.getUTCHours() * 60 + kst.getUTCMinutes()))
  if (left <= 0) return '곧 시작해요'
  return left >= 60 ? `${Math.floor(left / 60)}시간 ${left % 60}분 남음` : `${left}분 남음`
}

/** 별점을 물어도 되나: 협상한 날 13시(팀 시간)가 지났으면. createdAt은 UTC 'YYYY-MM-DD HH:MM:SS'. */
export function afterLunch(createdAt: string, now = new Date(), lunchEnd = 13): boolean {
  const made = new Date(Date.parse(createdAt.replace(' ', 'T') + 'Z') + KST_MS)
  const kst = new Date(now.getTime() + KST_MS)
  const day = (d: Date) => d.toISOString().slice(0, 10)
  return day(kst) > day(made) || kst.getUTCHours() >= lunchEnd
}

export const parseJSON = <T,>(s: string | null | undefined, fallback: T): T => {
  try { return s ? (JSON.parse(s) as T) : fallback } catch { return fallback }
}

/** 식당 분류 → 아이콘과 바탕색 (카카오 분류 이름에 든 단어로 고른다). */
const CATS: [RegExp, string, string][] = [
  [/일식|초밥|돈까스|라멘|우동|회/, '🍣', '#E8F0FE'], [/중식|중국|짬뽕|마라/, '🥟', '#FDECEC'], [/분식|떡볶이|김밥/, '🍢', '#FFF4D6'],
  [/양식|파스타|피자|이탈리/, '🍝', '#FFF0E8'], [/샐러드|포케|샌드위치|카페|베이커리|빵/, '🥗', '#E6F6EC'],
  [/버거|패스트|치킨/, '🍔', '#FFF4D6'], [/고기|구이|갈비|삼겹|육/, '🥩', '#FDECEC'],
  [/아시아|베트남|태국|쌀국수|인도/, '🍜', '#F3E8FD'], [/한식|국밥|찌개|탕|백반|국수|냉면|칼국수/, '🍚', '#FFF0E8'],
]
export function categoryIcon(category: string): [string, string] {
  const hit = CATS.find(([re]) => re.test(category))
  return hit ? [hit[1], hit[2]] : ['🍽️', '#F2F4F6']
}
