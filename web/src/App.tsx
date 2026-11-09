import { useCallback, useEffect, useState } from 'react'
import { api, type Day, type Meta, type Pending, type User } from './api'
import { afterLunch, dayLabel } from './lib'
import { faces, History, Home, Picker, Prefs, ProfileForm, Rate } from './screens'
import { ToastHost, useToast } from './ui'

type Tab = 'home' | 'prefs' | 'history' | 'rate' | 'me'
const TABS: [Tab, string, string][] = [['home', '오늘', '🍱'], ['prefs', '취향', '✏️'], ['history', '기록', '📜'], ['rate', '별점', '⭐'], ['me', '나', '🙂']]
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
  if (!me) return <Frame meta={meta}><Picker users={users} face={face} onPick={pick} onNew={() => pick(NEW)} /></Frame>
  if (me === NEW) return <Frame meta={meta}><ProfileForm meta={meta} uid={null}
    onSaved={async (id) => { await reload(); pick(id) }} onCancel={users.length ? () => pick(null) : undefined} /></Frame>

  return (
    <Frame meta={meta} me={{ name: names[me], face: face[me], onSwitch: () => pick(null) }}>
      {pending[0] && tab !== 'rate' && (
        <button onClick={() => setTab('rate')} className="pop-in mb-4 flex w-full items-center gap-3 rounded-2xl bg-brand-soft px-4 py-3 text-left">
          <span className="text-2xl" aria-hidden>🍽️</span>
          <span className="flex-1"><b>{pending[0].restaurant}</b> 어땠어요?<span className="block text-sm text-muted">별점을 남기면 다음 추천에 반영돼요</span></span>
          <span className="text-xl text-brand" aria-hidden>★★★</span>
        </button>)}
      {tab === 'home' && <Home meta={meta} me={me} users={users} names={names} face={face} day={day} reload={reload} goPrefs={() => setTab('prefs')} />}
      {tab === 'prefs' && <Prefs meta={meta} me={me} names={names} day={day} reload={reload} />}
      {tab === 'history' && <History me={me} names={names} face={face} />}
      {tab === 'rate' && <Rate me={me} pending={pending} reload={reload} />}
      {tab === 'me' && <ProfileForm meta={meta} uid={me} onSaved={() => { reload(); toast('저장했어요.') }} />}
      <nav aria-label="메뉴" className="fixed inset-x-0 bottom-0 z-40 border-t border-line bg-paper/95 pb-[env(safe-area-inset-bottom)] backdrop-blur">
        <ul className="mx-auto grid max-w-xl grid-cols-5">
          {TABS.map(([id, label, icon]) => (
            <li key={id}><button onClick={() => { setTab(id); scrollTo({ top: 0 }) }} aria-current={tab === id ? 'page' : undefined}
              className={`relative flex w-full flex-col items-center gap-0.5 py-2.5 text-xs font-semibold ${tab === id ? 'text-mine' : 'text-muted'}`}>
              <span className={`text-xl transition ${tab === id ? 'scale-110' : 'opacity-70 grayscale'}`} aria-hidden>{icon}</span>{label}
              {id === 'rate' && pending.length > 0 && <span className="absolute right-[30%] top-1.5 size-2 rounded-full bg-seal" />}
            </button></li>))}
        </ul>
      </nav>
    </Frame>
  )
}

function Frame({ meta, me, children }: { meta?: Meta; me?: { name: string; face: string; onSwitch: () => void }; children: React.ReactNode }) {
  return (
    <div className="mx-auto min-h-dvh max-w-xl px-4 pb-28">
      <header className="sticky top-0 z-30 -mx-4 mb-4 flex items-center gap-3 bg-paper/90 px-4 py-3 backdrop-blur">
        <span className="text-lg font-extrabold tracking-tight">🍱 점심 뭐 먹지</span>
        {meta && <span className="text-sm text-muted">{dayLabel(meta.today)}</span>}
        {me && <button onClick={me.onSwitch} title="다른 사람으로 바꾸기"
          className="ml-auto flex items-center gap-1.5 rounded-full border border-line bg-sheet py-1 pl-1.5 pr-3 text-sm font-semibold hover:border-brand">
          <span className="text-lg" aria-hidden>{me.face}</span>{me.name}</button>}
      </header>
      <main>{children}</main>
    </div>
  )
}
