// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, type Detail, type Meta } from './api'
import { Transcript } from './Negotiation'
import { Onboarding } from './Onboarding'
import { Prefs } from './screens'
import { TeamStats } from './Stats'
import { ToastHost } from './ui'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

const names = { a: '지훈', b: '수아', mediator: '중재자' }
const raw = (agent: string, round: number, action: string, rid: string, reason: string) =>
  ({ raw: JSON.stringify({ agent, round, action, target_restaurant_id: rid, reason, arguments: [] }), tokens_in: 0, tokens_out: 0, latency_ms: 0 })

function detail(status: 'agreed' | 'decided', test = false): Detail {
  return {
    negotiation: {
      id: 1, created_at: '2026-11-09 02:00:00', participants: '["a","b"]', status, rounds: 2, result_restaurant_id: 'y',
      context: JSON.stringify({ date: '2026-11-09', shortlist: ['x', 'y'], backups: ['x'], ...(test ? { test: true } : {}) }),
    },
    messages: [raw('a', 1, 'propose', 'x', '흰돌 가요.'), raw('b', 1, 'propose', 'y', '곰탕 좋아요.'),
      ...(status === 'decided' ? [raw('mediator', 2, 'decide', 'y', '그룹 점수가 가장 높아요.')] : [])],
    candidates: {
      x: { id: 'x', name: '흰돌', category: '일식', walk_min: 2, tags: [] },
      y: { id: 'y', name: '한우스지맑은곰탕', category: '한식', walk_min: 7, tags: [] },
    },
    predictions: [], concessions: { a: 1 },
  }
}

describe('협상 화면', () => {
  it('판정으로 끝나면 식권에 판정 도장과 이유, 탁자에는 선두 대신 판정', () => {
    render(<Transcript d={detail('decided')} names={names} me="b" />)
    expect(screen.getByRole('heading', { name: '한우스지맑은곰탕' })).toBeTruthy()
    expect(screen.getAllByRole('img', { name: '판정' }).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/그룹 점수가 가장 높아요/).length).toBeGreaterThan(0)
    expect(screen.getByRole('img', { name: '중재자 판정 한우스지맑은곰탕' })).toBeTruthy()
  })

  it('합의는 합의 도장, 테스트 협상은 표시', () => {
    render(<Transcript d={detail('agreed', true)} names={names} me="b" />)
    expect(screen.getByRole('img', { name: '합의' })).toBeTruthy()
    expect(screen.getByText('🧪 테스트 협상')).toBeTruthy()
  })

  it('진행 중이면 참여자에게 귓속말 버튼, 반영된 발언에는 귓속말 표시', async () => {
    const send = vi.spyOn(api, 'whisper').mockResolvedValue({ saved: true })
    const base = detail('agreed')
    const d: Detail = { ...base, negotiation: { ...base.negotiation, status: 'running', result_restaurant_id: null },
      whispers: [{ user_id: 'a', kind: 'hold', round: 1, text: null }] }
    render(<ToastHost><Transcript d={d} names={names} me="b" /></ToastHost>)
    expect(screen.getByText('🤫 귓속말')).toBeTruthy()  // 지훈의 1라운드 발언
    fireEvent.click(screen.getByRole('button', { name: '양보해도 돼' }))
    await waitFor(() => expect(send).toHaveBeenCalledWith(1, 'concede', undefined))
    cleanup()
    render(<ToastHost><Transcript d={d} names={names} me="x" /></ToastHost>)  // 참여자가 아니면 없다
    expect(screen.queryByRole('button', { name: '양보해도 돼' })).toBeNull()
  })
})

describe('팀 들어가기와 취향', () => {
  it('초대 링크로 들어오면 이름을 넣고 그 팀에 새 프로필로 들어간다', async () => {
    history.replaceState(null, '', '/?join=abc')
    vi.spyOn(api, 'invite').mockResolvedValue({ team: { id: 't', name: '판교팀', company: '어느회사', address: '판교역로' } })
    const join = vi.spyOn(api, 'join').mockResolvedValue({ user_id: 'u_new' })
    const done = vi.fn()
    render(<ToastHost><Onboarding nickname="맛집탐험가" onDone={done} /></ToastHost>)
    expect(await screen.findByRole('heading', { name: '판교팀에 들어가기' })).toBeTruthy()
    fireEvent.change(screen.getByLabelText('팀에서 쓸 이름'), { target: { value: '하늘' } })
    fireEvent.click(screen.getByRole('button', { name: '이 팀으로 시작하기' }))
    await waitFor(() => expect(join).toHaveBeenCalledWith('abc', expect.objectContaining({ name: '하늘' })))
    expect(done).toHaveBeenCalledWith(true)
    expect(location.search).toBe('')  // 들어간 뒤에는 초대 코드를 주소에서 지운다
  })

  it('초대 링크 없이 오면 새 팀 만들기 (카카오 닉네임을 이름 기본값으로)', () => {
    history.replaceState(null, '', '/')
    render(<ToastHost><Onboarding nickname="맛집탐험가" onDone={() => {}} /></ToastHost>)
    expect(screen.getByRole('heading', { name: '새 팀 만들기' })).toBeTruthy()
    expect((screen.getByLabelText('팀에서 쓸 내 이름') as HTMLInputElement).value).toBe('맛집탐험가')
  })

  it('고른 칩과 한마디를 저장하고, 한마디는 서버에서 해석하게 한다', async () => {
    const meta = {
      today: '2026-11-09', run_at: '11:00', note_label: '', polarizing: [], default_character: {}, characters: [],
      questions: [{ id: 'kinds', label: '오늘 어떤 종류가 당기나요?', multi: true, options: ['밥', '국물'] },
        { id: 'tastes', label: '어떤 맛이 좋아요?', multi: true, options: ['담백'] },
        { id: 'walk', label: '오늘 얼마나 걸을 수 있어요?', multi: false, options: ['5분'] }],
    } as unknown as Meta
    const save = vi.spyOn(api, 'saveInput').mockResolvedValue({ answers: {}, understood: null, warning: null })
    render(<Prefs meta={meta} me="b" names={names} day={{ inputs: {}, participants: ['a', 'b'], negotiation_id: null }} reload={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: '국물' }))
    fireEvent.change(screen.getByLabelText('한마디로 말해도 돼요'), { target: { value: '해장하고 싶어요' } })
    fireEvent.click(screen.getByRole('button', { name: '저장' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith('2026-11-09', { kinds: ['국물'], note: '해장하고 싶어요' }, true))
  })
})

describe('칭호', () => {
  it('그 달 배지가 대화의 이름 밑에 칭호로, 여러 개면 모두', async () => {
    vi.spyOn(api, 'stats').mockResolvedValue({ month: '2026-08', negotiations: 1, agreed: 1, decided: 0, avg_rounds: 2,
      places: [], weekly: [], quote: null, badges: [
        { key: 'concede', title: '양보왕', emoji: '🕊️', desc: '양보 포인트', user_id: 'a', count: 2 },
        { key: 'stubborn', title: '고집왕', emoji: '🪨', desc: '반대·절충안', user_id: 'a', count: 3 }] })
    const base = detail('agreed')
    const d: Detail = { ...base, negotiation: { ...base.negotiation, context: JSON.stringify({ date: '2026-08-03', shortlist: ['x', 'y'] }) } }
    render(<Transcript d={d} names={names} me="b" />)
    expect(await screen.findByText('🕊️ 양보왕')).toBeTruthy()
    expect(screen.getByText('🪨 고집왕')).toBeTruthy()
    expect(api.stats).toHaveBeenCalledWith('2026-08')
  })
})

describe('팀 기록', () => {
  it('배지·명대사·자주 간 곳을 보이고, 기록이 없는 달은 빈 화면', async () => {
    const stats = vi.spyOn(api, 'stats').mockImplementation(async (month) => month === '2026-11'
      ? { month, negotiations: 3, agreed: 2, decided: 1, avg_rounds: 2.3, places: [{ name: '흰돌', count: 2 }],
        weekly: [{ week: '2026-11-02', avg: 4.2, ratings: 5 }],
        badges: [{ key: 'concede', title: '양보왕', emoji: '🕊️', desc: '양보 포인트', user_id: 'a', count: 1.5 }],
        quote: { week: '2026-11-02', agent: 'b', name: '수아', reason: '국물은 진리죠.', why: '짧고 굵다' } }
      : { month, negotiations: 0, agreed: 0, decided: 0, avg_rounds: null, places: [], weekly: [], badges: [], quote: null })
    const meta = { today: '2026-11-13' } as Meta
    render(<TeamStats meta={meta} names={names} face={{}} />)
    expect(await screen.findByText('“국물은 진리죠.”')).toBeTruthy()
    expect(screen.getByText('양보왕')).toBeTruthy()
    expect(screen.getByText('지훈')).toBeTruthy()
    expect(screen.getByText('1.5')).toBeTruthy()
    expect(screen.queryByText('내 배지')).toBeNull()  // me 없이 그리면 강조 없음
    fireEvent.click(screen.getByRole('button', { name: '지난달' }))
    expect(await screen.findByText('이 달에는 함께 정한 점심이 없어요')).toBeTruthy()
    expect(stats).toHaveBeenLastCalledWith('2026-10')
  })
})
