import { describe, expect, it } from 'vitest'
import type { Message } from './api'
import { afterLunch, dayLabel, leaderOf, markNames, shortName, standings, untilRun } from './lib'

const at = (kst: string) => new Date(Date.parse(kst + '+09:00'))
const say = (agent: string, action: Message['action'], rid: string): Message =>
  ({ agent, round: 1, action, target_restaurant_id: rid, reason: '', arguments: [] })

describe('lib', () => {
  it('날짜와 남은 시간은 팀 시간(KST)으로', () => {
    expect(dayLabel('2026-11-09')).toBe('11월 9일 월요일')
    expect(untilRun('11:00', at('2026-11-09T10:22:00'))).toBe('38분 남음')
    expect(untilRun('11:00', at('2026-11-09T08:30:00'))).toBe('2시간 30분 남음')
    expect(untilRun('11:00', at('2026-11-09T11:05:00'))).toBe('곧 시작해요')
  })

  it('별점은 협상한 날 13시가 지나야 묻는다', () => {
    const made = '2026-11-09 02:00:04' // UTC = 11:00 협상
    expect(afterLunch(made, at('2026-11-09T12:30:00'))).toBe(false)
    expect(afterLunch(made, at('2026-11-09T13:00:00'))).toBe(true)
    expect(afterLunch(made, at('2026-11-10T09:00:00'))).toBe(true)
  })

  it('선두는 지지가 가장 많은 곳, 동점이면 없음', () => {
    const s = standings([say('a', 'propose', 'x'), say('b', 'propose', 'y'), say('c', 'support', 'x')], ['x', 'y'])
    expect(s.pool[0]).toBe('x')
    expect(leaderOf(s.pool, s.backers)).toBe('x')
    const tie = standings([say('a', 'propose', 'x'), say('b', 'propose', 'y')], ['x', 'y'])
    expect(leaderOf(tie.pool, tie.backers)).toBeNull()
  })

  it('가게·사람 이름을 표시한다 (지점 이름 뺀 것도)', () => {
    expect(shortName('싸움의고수 문정법조타운점')).toBe('싸움의고수')
    const p = markNames('수아님, 싸움의고수보다 담옥이 좋아요', ['수아'], ['싸움의고수 문정법조타운점', '담옥'])
    expect(p.filter((x) => x.kind).map((x) => [x.text, x.kind])).toEqual(
      [['수아님', 'person'], ['싸움의고수', 'place'], ['담옥', 'place']])
  })
})
