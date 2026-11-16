import { useCallback, useEffect, useState } from 'react'
import { api, type Day, type Me, type Meta, type Pending, type User } from './api'
import { afterLunch, dayLabel } from './lib'
import { Login, Onboarding } from './Onboarding'
import { faces, History, Home, Prefs, ProfileForm, Rate } from './screens'
import { TeamStats } from './Stats'
import { inviteLink, TeamSettings } from './Team'
import { ToastHost, useToast } from './ui'

type Tab = 'home' | 'prefs' | 'history' | 'stats' | 'rate' | 'me' | 'team'
const TABS: [Tab, string][] = [['home', '오늘'], ['prefs', '내 취향'], ['history', '지난 점심'], ['stats', '팀 기록'], ['rate', '별점'], ['me', '내 프로필'], ['team', '팀 설정']]

export default function App() {
  return <ToastHost><Shell /></ToastHost>
}

function Shell() {
  const toast = useToast()
  const [meta, setMeta] = useState<Meta | null>(null)
  const [who, setWho] = useState<Me | null | undefined>(undefined) // undefined: 아직 모름, null: 로그인 전
  const [users, setUsers] = useState<User[]>([])
  const [day, setDay] = useState<Day | null>(null)
  const [tab, setTab] = useState<Tab>('home')
  const [pending, setPending] = useState<Pending[]>([])
  const [error, setError] = useState<string | null>(null)

  const me = who?.user?.id ?? null
  const reload = useCallback(async () => {
    try {
      const [m, w] = await Promise.all([api.meta(), api.me()])
      setMeta(m); setWho(w); setError(null)
      if (w?.user) {
        const [u, d] = await Promise.all([api.users(), api.day(m.today)])
        setUsers(u); setDay(d)
      }
    } catch (e) { setError((e as Error).message) }
  }, [])
  useEffect(() => { reload() }, [reload])
  useEffect(() => {
    if (me) api.pending().then((p) => setPending(p.filter((x) => afterLunch(x.created_at)))).catch(() => {})
  }, [me, day])
  useEffect(() => { // 카카오 로그인을 취소했거나 실패하면 돌아온 주소에 표시된다
    const err = new URLSearchParams(location.search).get('login_error')
    if (err) { toast('카카오 로그인을 마치지 못했어요. 다시 시도해 주세요.'); const u = new URL(location.href); u.searchParams.delete('login_error'); history.replaceState(null, '', u) }
  }, [toast])

  const logout = async () => { await api.logout().catch(() => {}); setWho(null); setTab('home') }
  const invite = async () => {
    const link = inviteLink(who?.team?.invite_code)
    try { await navigator.clipboard.writeText(link); toast('초대 링크를 복사했어요. 팀원에게 보내 주세요.') }
    catch { toast(`초대 링크: ${link}`) }
  }
  if (error) return <Frame><div className="py-20 text-center"><p className="text-5xl">🥢</p><p className="mt-3 font-bold">{error}</p>
    <button className="mt-4 rounded-xl bg-brand px-4 py-2 font-semibold text-white" onClick={reload}>다시 시도</button></div></Frame>
  const loading = <Frame><p className="py-24 text-center text-muted"><span className="typing">불러오는 중<span /><span /><span /></span></p></Frame>
  if (!meta || who === undefined) return loading
  if (who === null) return <Frame meta={meta}><Login meta={meta} onDone={reload} /></Frame>
  if (!who.user || !me) return <Frame meta={meta} me={{ name: who.account.nickname, face: '🙂', onLogout: logout }}>
    <Onboarding nickname={who.account.nickname} onDone={async (fresh) => { await reload(); setTab(fresh ? 'me' : 'home') }} /></Frame>
  if (!day) return loading

  const names: Record<string, string> = Object.fromEntries(users.map((u) => [u.id, u.name]))
  names.mediator = '중재자'
  const face = faces(users, day)
  const nav = { tab, pending: pending.length, go: (t: Tab) => { setTab(t); scrollTo({ top: 0 }) } }
  return (
    <Frame meta={meta} team={who.team?.name} me={{ name: names[me] ?? who.user.name, face: face[me], onLogout: logout, onInvite: invite }} nav={nav}>
      {pending[0] && tab !== 'rate' && (
        <button onClick={() => setTab('rate')} className="pop-in mb-6 flex w-full items-center gap-4 rounded-[20px] bg-brand-soft px-5 py-4 text-left">
          <span className="text-2xl" aria-hidden>🍽️</span>
          <span className="flex-1"><b>{pending[0].restaurant}</b> 어땠어요? <span className="text-muted">별점을 남기면 다음 추천에 반영돼요</span></span>
          <span className="font-semibold text-mine">별점 남기기 ›</span>
        </button>)}
      {tab === 'home' && <Home meta={meta} me={me} users={users} names={names} face={face} day={day} reload={reload} />}
      {tab === 'prefs' && <div className="max-w-3xl"><Prefs meta={meta} me={me} names={names} day={day} reload={reload} /></div>}
      {tab === 'history' && <History me={me} names={names} face={face} />}
      {tab === 'stats' && <TeamStats meta={meta} me={me} names={names} face={face} />}
      {tab === 'rate' && <Rate pending={pending} reload={reload} />}
      {tab === 'me' && <div className="max-w-4xl"><ProfileForm meta={meta} onSaved={() => { reload(); toast('저장했어요.') }} /></div>}
      {tab === 'team' && <TeamSettings me={me} members={users} onChanged={reload} />}
    </Frame>
  )
}

type Nav = { tab: Tab; pending: number; go: (t: Tab) => void }

function Frame({ meta, team, me, nav, children }: {
  meta?: Meta; team?: string; nav?: Nav; children: React.ReactNode
  me?: { name: string; face: string; onLogout: () => void; onInvite?: () => void }
}) {
  return (
    <div className="min-h-dvh">
      <header className="sticky top-0 z-30 bg-white/90 shadow-[0_1px_0_rgba(16,24,40,.06)] backdrop-blur">
        <div className="mx-auto flex h-16 max-w-6xl items-center gap-6 px-8">
          <span className="flex items-baseline gap-3">
            <span className="whitespace-nowrap text-xl font-extrabold tracking-tight">🍱 점심 뭐 먹지</span>
            {meta && <span className="hidden whitespace-nowrap text-sm text-muted xl:inline">{team ? `${team} · ` : ''}{dayLabel(meta.today)}</span>}
          </span>
          {nav && <nav aria-label="메뉴" className="flex h-full gap-1">
            {TABS.map(([id, label]) => (
              <button key={id} onClick={() => nav.go(id)} aria-current={nav.tab === id ? 'page' : undefined}
                className={`relative h-full whitespace-nowrap px-3 font-semibold transition ${nav.tab === id
                  ? 'text-ink after:absolute after:inset-x-3 after:bottom-0 after:h-[3px] after:rounded-full after:bg-brand' : 'text-muted hover:text-ink'}`}>
                {label}{id === 'rate' && nav.pending > 0 && <span className="absolute right-1.5 top-4 size-2 rounded-full bg-seal" aria-label="남길 별점 있음" />}
              </button>))}
          </nav>}
          {me && <div className="ml-auto flex items-center gap-2">
            {me.onInvite && <button onClick={me.onInvite} className="whitespace-nowrap rounded-full px-3 py-1.5 text-sm font-semibold text-mine hover:bg-brand-soft">팀원 초대</button>}
            <button onClick={me.onLogout} title="로그아웃"
              className="flex items-center gap-2 rounded-full bg-fill py-1 pl-1.5 pr-4 font-semibold hover:bg-[#E9ECEF]">
              <span className="text-xl" aria-hidden>{me.face}</span>{me.name}<span className="text-sm text-muted">로그아웃</span></button>
          </div>}
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-8 py-8">{children}</main>
    </div>
  )
}
