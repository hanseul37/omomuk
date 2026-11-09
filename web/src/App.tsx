import { useCallback, useEffect, useState } from 'react'
import { api, type Day, type Meta, type Pending, type User } from './api'
import { afterLunch, dayLabel } from './lib'
import { faces, History, Home, Picker, Prefs, ProfileForm, Rate } from './screens'
import { ToastHost, useToast } from './ui'

type Tab = 'home' | 'prefs' | 'history' | 'rate' | 'me'
const TABS: [Tab, string][] = [['home', '오늘'], ['prefs', '내 취향'], ['history', '지난 점심'], ['rate', '별점'], ['me', '내 프로필']]
const NEW = '__new__'

// 로그인 대신 이름을 고른다. ?user=<id>로 즐겨찾기 가능하고, 이 기기에도 기억한다.
const remembered = () => new URLSearchParams(location.search).get('user') ?? localStorage.getItem('lunch.user')
function remember(uid: string | null) {
  const url = new URL(location.href)
  if (uid) { url.searchParams.set('user', uid); localStorage.setItem('lunch.user', uid) }
  else { url.searchParams.delete('user'); localStorage.removeItem('lunch.user') }
  history.replaceState(null, '', url)
}

export default function App() {
  return <ToastHost><Shell /></ToastHost>
}

function Shell() {
  const toast = useToast()
  const [meta, setMeta] = useState<Meta | null>(null)
  const [users, setUsers] = useState<User[]>([])
  const [day, setDay] = useState<Day | null>(null)
  const [me, setMe] = useState<string | null>(remembered)
  const [tab, setTab] = useState<Tab>('home')
  const [pending, setPending] = useState<Pending[]>([])
  const [error, setError] = useState<string | null>(null)

  const reload = useCallback(async () => {
    try {
      const m = await api.meta()
      const [u, d] = await Promise.all([api.users(), api.day(m.today)])
      setMeta(m); setUsers(u); setDay(d); setError(null)
    } catch (e) { setError((e as Error).message) }
  }, [])
  useEffect(() => { reload() }, [reload])
  useEffect(() => {
    if (me && me !== NEW) api.pending(me).then((p) => setPending(p.filter((x) => afterLunch(x.created_at)))).catch(() => {})
  }, [me, day])
  useEffect(() => { // 지운 사람을 기억하고 있으면 다시 고르게
    if (users.length && me && me !== NEW && !users.some((u) => u.id === me)) { setMe(null); remember(null) }
  }, [users, me])

  const pick = (uid: string | null) => { setMe(uid); if (uid !== NEW) remember(uid); setTab('home') }
  if (error) return <Frame><div className="py-20 text-center"><p className="text-5xl">🥢</p><p className="mt-3 font-bold">{error}</p>
    <button className="mt-4 rounded-xl bg-brand px-4 py-2 font-semibold text-white" onClick={reload}>다시 시도</button></div></Frame>
  if (!meta || !day) return <Frame><p className="py-24 text-center text-muted"><span className="typing">불러오는 중<span /><span /><span /></span></p></Frame>

  const names: Record<string, string> = Object.fromEntries(users.map((u) => [u.id, u.name]))
  names.mediator = '중재자'
  const face = faces(users, day)
  if (!me) return <Frame meta={meta}><div className="mx-auto max-w-3xl"><Picker users={users} face={face} onPick={pick} onNew={() => pick(NEW)} /></div></Frame>
  if (me === NEW) return <Frame meta={meta}><ProfileForm meta={meta} uid={null}
    onSaved={async (id) => { await reload(); pick(id) }} onCancel={users.length ? () => pick(null) : undefined} /></Frame>

  const nav = { tab, pending: pending.length, go: (t: Tab) => { setTab(t); scrollTo({ top: 0 }) } }
  return (
    <Frame meta={meta} me={{ name: names[me], face: face[me], onSwitch: () => pick(null) }} nav={nav}>
      {pending[0] && tab !== 'rate' && (
        <button onClick={() => setTab('rate')} className="pop-in mb-6 flex w-full items-center gap-4 rounded-2xl bg-brand-soft px-5 py-3.5 text-left">
          <span className="text-2xl" aria-hidden>🍽️</span>
          <span className="flex-1"><b>{pending[0].restaurant}</b> 어땠어요? <span className="text-muted">별점을 남기면 다음 추천에 반영돼요</span></span>
          <span className="font-semibold text-mine">별점 남기기 ›</span>
        </button>)}
      {tab === 'home' && <Home meta={meta} me={me} users={users} names={names} face={face} day={day} reload={reload} />}
      {tab === 'prefs' && <div className="max-w-3xl"><Prefs meta={meta} me={me} names={names} day={day} reload={reload} /></div>}
      {tab === 'history' && <History me={me} names={names} face={face} />}
      {tab === 'rate' && <Rate me={me} pending={pending} reload={reload} />}
      {tab === 'me' && <div className="max-w-4xl"><ProfileForm meta={meta} uid={me} onSaved={() => { reload(); toast('저장했어요.') }} /></div>}
    </Frame>
  )
}

type Nav = { tab: Tab; pending: number; go: (t: Tab) => void }

function Frame({ meta, me, nav, children }: {
  meta?: Meta; me?: { name: string; face: string; onSwitch: () => void }; nav?: Nav; children: React.ReactNode
}) {
  return (
    <div className="min-h-dvh">
      <header className="sticky top-0 z-30 border-b border-line bg-paper/90 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-6xl items-center gap-8 px-8">
          <span className="flex items-baseline gap-3">
            <span className="text-xl font-extrabold tracking-tight">🍱 점심 뭐 먹지</span>
            {meta && <span className="text-sm text-muted">{dayLabel(meta.today)}</span>}
          </span>
          {nav && <nav aria-label="메뉴" className="flex h-full gap-1">
            {TABS.map(([id, label]) => (
              <button key={id} onClick={() => nav.go(id)} aria-current={nav.tab === id ? 'page' : undefined}
                className={`relative h-full px-4 font-semibold transition ${nav.tab === id
                  ? 'text-ink after:absolute after:inset-x-3 after:bottom-0 after:h-[3px] after:rounded-full after:bg-brand' : 'text-muted hover:text-ink'}`}>
                {label}{id === 'rate' && nav.pending > 0 && <span className="absolute right-1.5 top-4 size-2 rounded-full bg-seal" aria-label="남길 별점 있음" />}
              </button>))}
          </nav>}
          {me && <button onClick={me.onSwitch} title="다른 사람으로 바꾸기"
            className="ml-auto flex items-center gap-2 rounded-full border border-line bg-sheet py-1 pl-1.5 pr-4 font-semibold hover:border-brand">
            <span className="text-xl" aria-hidden>{me.face}</span>{me.name}<span className="text-sm text-muted">바꾸기</span></button>}
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-8 py-8">{children}</main>
    </div>
  )
}
