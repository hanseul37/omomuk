// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, type Detail, type Meta } from './api'
import { Transcript } from './Negotiation'
import { Picker, Prefs } from './screens'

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
})

describe('사람 고르기와 취향', () => {
  it('이름을 누르면 그 사람으로 들어간다', () => {
    const onPick = vi.fn()
    render(<Picker users={[{ id: 'b', name: '수아' }]} face={{ b: '🐼' }} onPick={onPick} onNew={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: '수아' }))
    expect(onPick).toHaveBeenCalledWith('b')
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
    await waitFor(() => expect(save).toHaveBeenCalledWith('2026-11-09', 'b', { kinds: ['국물'], note: '해장하고 싶어요' }, true))
  })
})
