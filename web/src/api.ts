// 앱 API(src/lunch/api.py) 호출. 운영은 nginx, 개발은 Vite가 /api를 앱 API로 넘긴다.

export type Question = { id: string; label: string; multi: boolean; options: string[] }
export type Character = { name: string; style: Style; desc: string }
export type Style = 'peacemaker' | 'negotiator' | 'stubborn'
export type Meta = {
  today: string; run_at: string; questions: Question[]; note_label: string; polarizing: string[]
  default_character: Record<Style, string>; characters: Character[]
}
export type User = { id: string; name: string }
export type Answers = Record<string, unknown> & { skip?: boolean; note?: string }
export type Day = { inputs: Record<string, Answers>; participants: string[]; negotiation_id: number | null }
export type Restaurant = {
  id: string; name: string; category: string; walk_min: number; tags: string[]; place_url?: string
  menus?: { name: string; price?: number | null }[]; is_active?: number; closed_weekdays?: number[]
}
export type Argument = { kind: 'menu' | 'fairness' | 'group'; to?: string | null; menu?: string | null }
export type Message = {
  agent: string; round: number; action: Action; target_restaurant_id: string; reason: string
  score?: number | null; concession?: string | null; arguments: Argument[]; persuaded_by?: string | null
}
export type Action = 'propose' | 'counter_propose' | 'support' | 'concede' | 'object' | 'veto' | 'decide'
export type MessageRow = { raw: string; tokens_in: number; tokens_out: number; latency_ms: number }
export type NegotiationRow = {
  id: number; created_at: string; participants: string; context: string; status: string; rounds: number | null
  result_restaurant_id: string | null; restaurant?: string | null; total_tokens?: number
  llm_models?: string; prompt_version?: string; predictor_version?: string
}
export type Detail = {
  negotiation: NegotiationRow; messages: MessageRow[]; candidates: Record<string, Restaurant>
  predictions: [string, string, number][]; concessions: Record<string, number>
}
export type Profile = {
  name: string; negotiation_style: Style; hard_constraints: { allergies?: string[]; never?: string[] }
  preferences: { categories?: string[]; tastes?: string[]; character?: string }; private: Record<string, string>
}
export type Pending = { id: number; restaurant: string; rid: string; created_at: string; users: string[] }
export type Menu = { id: number; name: string; price?: number | null }
export type Job = { status: string; negotiation_id: number | null; message: string | null }

export class ApiError extends Error {}

async function call<T>(method: string, path: string, body?: unknown, params?: Record<string, string>): Promise<T> {
  const q = params ? `?${new URLSearchParams(params)}` : ''
  let r: Response
  try {
    r = await fetch(`/api${path}${q}`, {
      method, headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    })
  } catch {
    throw new ApiError('앱 서버에 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.')
  }
  if (!r.ok) {
    const detail = await r.json().then((j) => j.detail).catch(() => null)
    throw new ApiError(typeof detail === 'string' ? detail : `요청이 실패했어요 (${r.status})`)
  }
  return r.json()
}

export const api = {
  meta: () => call<Meta>('GET', '/meta'),
  users: () => call<User[]>('GET', '/users'),
  day: (day: string) => call<Day>('GET', `/days/${day}`),
  pastInputs: (uid: string, before: string) => call<Answers[]>('GET', `/users/${uid}/past-inputs`, undefined, { before }),
  saveInput: (day: string, uid: string, answers: Answers, parse = false) =>
    call<{ answers: Answers; understood: string | null; warning: string | null }>(
      'PUT', `/days/${day}/inputs/${uid}`, answers, parse ? { parse: '1' } : undefined),
  profile: (uid: string) => call<Profile>('GET', `/users/${uid}/profile`),
  saveProfile: (uid: string | null, p: Omit<Profile, 'private'> & { private: Record<string, string> }) =>
    uid ? call<{ id: string }>('PUT', `/users/${uid}/profile`, p) : call<{ id: string }>('POST', '/users', p),
  negotiations: () => call<NegotiationRow[]>('GET', '/negotiations'),
  detail: (nid: number) => call<Detail>('GET', `/negotiations/${nid}/detail`),
  start: (body: { users?: string[]; date?: string; force?: boolean }) =>
    call<{ job_id: string }>('POST', '/negotiations', body),
  job: (id: string) => call<Job>('GET', `/jobs/${id}`),
  pending: (uid: string) => call<Pending[]>('GET', '/feedback/pending', undefined, { user: uid }),
  saveFeedback: (nid: number, uid: string, satisfaction: number, menu_item_id?: number | null) =>
    call('POST', '/feedback', { negotiation_id: nid, user_id: uid, satisfaction, menu_item_id }),
  restaurants: () => call<Restaurant[]>('GET', '/restaurants'),
  menus: () => call<Record<string, Menu[]>>('GET', '/menus'),
  addMenu: (rid: string, name: string, price: number | null, uid: string) =>
    call<{ id: number }>('POST', `/restaurants/${rid}/menus`, { name, price, user_id: uid }),
  setClosedWeekdays: (rid: string, weekdays: number[]) =>
    call('PUT', `/restaurants/${rid}/closed-weekdays`, { weekdays }),
  eventsUrl: (nid: number) => `/api/negotiations/${nid}/events`,
}
