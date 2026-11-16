// 앱 API(server/api.py) 호출. 운영은 nginx, 개발은 Vite가 /api를 앱 API로 넘긴다.
// 로그인은 카카오(세션 쿠키). 모든 데이터는 로그인한 사람의 팀 안에서만 보인다.

export type Question = { id: string; label: string; multi: boolean; options: string[] }
export type Character = { name: string; style: Style; desc: string }
export type Style = 'peacemaker' | 'negotiator' | 'stubborn'
export type Meta = {
  today: string; run_at: string; questions: Question[]; note_label: string; polarizing: string[]
  default_character: Record<Style, string>; characters: Character[]; dev_login?: boolean
}
export type Team = { id: string; name: string; company: string; address: string; invite_code?: string }
export type Me = { account: { nickname: string }; user: { id: string; name: string; team_id: string } | null; team: Team | null }
export type NewProfile = { name: string; negotiation_style: Style; hard_constraints: object; preferences: object; private?: object }
export type User = { id: string; name: string }
export type Answers = Record<string, unknown> & { skip?: boolean; note?: string }
export type Day = { inputs: Record<string, Answers>; participants: string[]; negotiation_id: number | null; running_id?: number | null }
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
  result_restaurant_id: string | null; restaurant?: string | null; category?: string | null; total_tokens?: number
  llm_models?: string; prompt_version?: string; predictor_version?: string
}
/** 협상 중 귓속말. round는 반영된 라운드(아직이면 null), text는 내가 보낸 것만 온다. */
export type Whisper = { user_id: string; kind: 'concede' | 'hold' | 'text'; round: number | null; text: string | null }
export type Detail = {
  negotiation: NegotiationRow; messages: MessageRow[]; candidates: Record<string, Restaurant>
  predictions: [string, string, number][]; concessions: Record<string, number>; whispers?: Whisper[]
}
export type Badge = { key: string; title: string; emoji: string; desc: string; user_id: string; count: number }
export type Stats = {
  month: string; negotiations: number; agreed: number; decided: number; avg_rounds: number | null
  places: { name: string; count: number }[]; weekly: { week: string; avg: number; ratings: number }[]
  badges: Badge[]; quote: { week: string; agent: string; name: string; reason: string; why: string | null } | null
}
export type Profile = {
  name: string; negotiation_style: Style; hard_constraints: { allergies?: string[]; never?: string[] }
  preferences: { categories?: string[]; tastes?: string[]; character?: string }; private: Record<string, string>
}
export type Pending = { id: number; restaurant: string; rid: string; created_at: string; users: string[] }
export type Menu = { id: number; name: string; price?: number | null }
export type Job = { status: string; negotiation_id: number | null; message: string | null }

export class ApiError extends Error { status = 0 }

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
    const e = new ApiError(typeof detail === 'string' ? detail : `요청이 실패했어요 (${r.status})`)
    e.status = r.status
    throw e
  }
  return r.json()
}

/** 처음 만든 프로필: 이름만 받고 나머지는 팀 식당을 가져온 뒤 '내 프로필'에서 채운다. */
export const starter = (name: string): NewProfile => ({ name, negotiation_style: 'negotiator', hard_constraints: {}, preferences: {} })

export const api = {
  meta: () => call<Meta>('GET', '/meta'),
  me: () => call<Me>('GET', '/me').catch((e: ApiError) => { if (e.status === 401) return null; throw e }),
  loginUrl: () => `/api/auth/kakao/login?next=${encodeURIComponent(location.pathname + location.search)}`,
  devLogin: (kakao_id: string) => call('POST', '/auth/dev-login', { kakao_id, nickname: kakao_id }),
  logout: () => call('POST', '/auth/logout'),
  createTeam: (body: { name: string; company: string; address: string; profile: NewProfile }) =>
    call<{ team: Team; user_id: string; job_id: string }>('POST', '/teams', body),
  team: () => call<Team & { restaurants: number; notify: boolean }>('GET', '/team'),
  editTeam: (body: { name: string; company: string; address: string }) => call<{ job_id: string | null }>('PUT', '/team', body),
  renewInvite: () => call<{ invite_code: string }>('POST', '/team/invite'),
  leaveTeam: () => call('POST', '/team/leave'),
  removeMember: (uid: string) => call('DELETE', `/team/members/${uid}`),
  setNotify: (url: string) => call<{ notify: boolean }>('PUT', '/team/notify', { url }),
  testNotify: () => call<{ sent: boolean }>('POST', '/team/notify/test'),
  /** 워커 작업(식당 가져오기 등)이 끝날 때까지 기다린다. */
  waitJob: async (id: string, limitMs = 10 * 60_000): Promise<Job> => {
    for (const end = Date.now() + limitMs; Date.now() < end;) {
      await new Promise((ok) => setTimeout(ok, 1500))
      const j = await api.job(id)
      if (['finished', 'failed', 'stopped', 'canceled'].includes(j.status)) return j
    }
    return { status: 'failed', negotiation_id: null, message: '10분이 지나도 끝나지 않았어요' }
  },
  invite: (code: string) => call<{ team: Team }>('GET', `/invites/${code}`),
  join: (code: string, profile: NewProfile) => call<{ user_id: string }>('POST', `/invites/${code}/join`, { profile }),
  users: () => call<User[]>('GET', '/users'),
  day: (day: string) => call<Day>('GET', `/days/${day}`),
  pastInputs: (before: string) => call<Answers[]>('GET', '/me/past-inputs', undefined, { before }),
  saveInput: (day: string, answers: Answers, parse = false) =>
    call<{ answers: Answers; understood: string | null; warning: string | null }>(
      'PUT', `/days/${day}/inputs/me`, answers, parse ? { parse: '1' } : undefined),
  profile: () => call<Profile>('GET', '/me/profile'),
  saveProfile: (p: Omit<Profile, 'private'> & { private: Record<string, string> }) => call<{ id: string }>('PUT', '/me/profile', p),
  negotiations: () => call<NegotiationRow[]>('GET', '/negotiations'),
  detail: (nid: number) => call<Detail>('GET', `/negotiations/${nid}/detail`),
  stats: (month: string) => call<Stats>('GET', '/team/stats', undefined, { month }),
  whisper: (nid: number, kind: Whisper['kind'], text?: string) =>
    call<{ saved: boolean }>('POST', `/negotiations/${nid}/whisper`, { kind, text }),
  start: (body: { users?: string[]; date?: string; force?: boolean }) =>
    call<{ job_id: string }>('POST', '/negotiations', body),
  job: (id: string) => call<Job>('GET', `/jobs/${id}`),
  pending: () => call<Pending[]>('GET', '/feedback/pending'),
  saveFeedback: (nid: number, satisfaction: number, menu_item_id?: number | null) =>
    call('POST', '/feedback', { negotiation_id: nid, satisfaction, menu_item_id }),
  restaurants: () => call<Restaurant[]>('GET', '/restaurants'),
  menus: () => call<Record<string, Menu[]>>('GET', '/menus'),
  addMenu: (rid: string, name: string, price: number | null) =>
    call<{ id: number }>('POST', `/restaurants/${rid}/menus`, { name, price }),
  setClosedWeekdays: (rid: string, weekdays: number[]) =>
    call('PUT', `/restaurants/${rid}/closed-weekdays`, { weekdays }),
  eventsUrl: (nid: number) => `/api/negotiations/${nid}/events`,
}
