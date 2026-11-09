import { useEffect, useMemo, useState } from 'react'
import { api, ApiError, type Answers, type Day, type Meta, type Menu, type Pending, type Profile, type Restaurant, type Style, type User } from './api'
import { AVATARS, dayLabel, parseJSON, untilRun } from './lib'
import { Transcript, useNegotiation } from './Negotiation'
import { Button, Chip, Empty, Section, useToast } from './ui'

type Names = Record<string, string>
const STYLE_WORD: Record<Style, string> = { peacemaker: '잘 양보함', negotiator: '적당히 맞춤', stubborn: '잘 안 물러섬' }
const MAIN = ['kinds', 'tastes', 'walk'] // 대부분은 이것만 고른다. 나머지는 접어 둔다

/** 동물은 협상 화면과 같게 오늘 참여자 순서로 (빠진 사람은 그 뒤). */
export const faces = (users: User[], day: Day | null) => {
  const order = [...(day?.participants ?? []), ...users.map((u) => u.id).filter((u) => !day?.participants.includes(u))]
  return Object.fromEntries(order.map((u, i) => [u, AVATARS[i % AVATARS.length]]))
}

// ---------- 누구세요? ----------
export function Picker({ users, face, onPick, onNew }: { users: User[]; face: Record<string, string>; onPick: (u: string) => void; onNew: () => void }) {
  return (
    <div className="pt-6">
      <div className="text-center">
        <div className="mx-auto grid size-20 place-content-center rounded-3xl bg-gradient-to-br from-[#FFB27D] to-brand text-4xl shadow-[0_8px_24px_rgba(255,107,44,.3)]" aria-hidden>🍱</div>
        <h1 className="mt-6 text-2xl font-extrabold tracking-tight">누구세요?</h1>
        <p className="mt-1 text-muted">이름을 누르면 시작해요. 다음부터는 바로 들어와요.</p>
      </div>
      <ul className="mt-7 grid grid-cols-2 gap-3 sm:grid-cols-3">
        {users.map((u) => (
          <li key={u.id}><button onClick={() => onPick(u.id)}
            className="card flex w-full flex-col items-center gap-2 py-6 transition hover:-translate-y-1 hover:shadow-[0_10px_30px_rgba(16,24,40,.1)]">
            <span className="grid size-16 place-items-center rounded-full bg-fill text-4xl" aria-hidden>{face[u.id]}</span><span className="text-lg font-bold">{u.name}</span>
          </button></li>))}
        <li><button onClick={onNew}
          className="flex h-full min-h-36 w-full flex-col items-center justify-center gap-2 rounded-[20px] border-2 border-dashed border-[#D1D6DB] text-muted transition hover:border-brand hover:text-mine">
          <span className="text-3xl" aria-hidden>＋</span><span className="font-bold">새 프로필</span>
        </button></li>
      </ul>
    </div>
  )
}

// ---------- 오늘 ----------
function TableRing({ people, inputs, me, names, face, runAt, done }: {
  people: string[]; inputs: Day['inputs']; me: string; names: Names; face: Record<string, string>; runAt: string; done: boolean
}) {
  const [left, setLeft] = useState(() => untilRun(runAt))
  useEffect(() => { const t = setInterval(() => setLeft(untilRun(runAt)), 30_000); return () => clearInterval(t) }, [runAt])
  const skipped = Object.entries(inputs).filter(([u, a]) => a.skip && !people.includes(u)).map(([u]) => u)
  const everyone = [...people, ...skipped]
  return (
    <div className="relative mx-auto aspect-square w-full max-w-[21rem]" role="img" aria-label={`오늘 ${runAt} 협상, 참여 ${people.length}명, ${left}`}>
      <div className="absolute inset-[30%] grid place-content-center rounded-full bg-gradient-to-br from-[#FFC4A0] to-[#FF8A4C] text-center text-white shadow-[0_10px_30px_rgba(255,107,44,.35)]">
        <b className="text-[2.1rem] font-extrabold leading-none tracking-tight">{runAt}</b>
        <span className="mt-1 text-sm opacity-95">{done ? '점심 정해짐' : left}</span>
      </div>
      {everyone.map((u, i) => {
        const a = (2 * Math.PI * i) / Math.max(1, everyone.length) - Math.PI / 2 // 12시 방향부터 시계 방향
        const state = skipped.includes(u) ? 'out' : u in inputs ? 'in' : 'base'
        return (
          <div key={u} className={`absolute w-20 -translate-x-1/2 -translate-y-1/2 text-center ${state === 'out' ? 'opacity-35' : ''}`}
            style={{ left: `${50 + 36 * Math.cos(a)}%`, top: `${50 + 36 * Math.sin(a)}%` }}>
            <div className={`mx-auto grid size-14 place-items-center rounded-full bg-white text-3xl shadow-[0_2px_10px_rgba(16,24,40,.12)] ${u === me ? 'ring-2 ring-brand' : ''}`}>{face[u]}</div>
            <div className={`mt-1 text-sm font-bold ${u === me ? 'text-mine' : ''}`}>{names[u]}</div>
            {state !== 'base' && <span className={`rounded-full px-2 py-0.5 text-[.68rem] font-semibold ${state === 'in' ? 'bg-[#E6F6EC] text-[#1A7F45]' : 'bg-fill text-muted'}`}>{state === 'in' ? '입력함' : '오늘 빠짐'}</span>}
          </div>)
      })}
    </div>
  )
}

export function Home({ meta, me, users, names, face, day, reload }: {
  meta: Meta; me: string; users: User[]; names: Names; face: Record<string, string>; day: Day; reload: () => void
}) {
  const toast = useToast()
  const [live, setLive] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [history, setHistory] = useState<Answers[]>([])
  const nid = live ?? day.negotiation_id
  const { d } = useNegotiation(nid)
  const prev = day.inputs[me] ?? {}
  useEffect(() => { api.pastInputs(me, meta.today).then(setHistory).catch(() => {}) }, [me, meta.today])

  const quick = async (answers: Answers, msg: string) => {
    await api.saveInput(meta.today, me, answers)
    toast(msg)
    reload()
  }
  const start = async (body: Parameters<typeof api.start>[0]) => {
    setBusy(true)
    try {
      const { job_id } = await api.start(body)
      for (;;) { // 협상 id가 생기면 실시간 화면으로 넘어간다 (실행은 워커가 끝까지 한다)
        const j = await api.job(job_id)
        if (j.negotiation_id) { setLive(j.negotiation_id); break }
        if (['finished', 'failed', 'stopped', 'canceled'].includes(j.status)) {
          toast(j.message ?? '협상을 시작하지 못했어요.'); break
        }
        await new Promise((r) => setTimeout(r, 800))
      }
    } catch (e) { toast((e as ApiError).message) } finally { setBusy(false) }
  }

  const people = day.participants
  const decided = day.negotiation_id != null
  return (
    <div className="grid items-start gap-10 lg:grid-cols-[minmax(0,1fr)_21rem]">
      <div className="min-w-0">
        {nid != null
          ? d ? <Transcript d={d} names={names} face={face} me={me} freshFrom={live ? 0 : undefined} />
            : <p className="py-16 text-center text-muted"><span className="typing">협상을 불러오는 중<span /><span /><span /></span></p>
          : <Prefs meta={meta} me={me} names={names} day={day} reload={reload} />}
      </div>
      <aside className="space-y-5 lg:sticky lg:top-24">
        <div className="card px-5 pb-6 pt-8">
          <TableRing people={people} inputs={day.inputs} me={me} names={names} face={face} runAt={meta.run_at} done={decided} />
          <p className="text-center text-muted">{decided ? `오늘은 ${people.length}명이 함께 정했어요.` : `${meta.run_at}에 ${people.length}명이 함께 정해요.`}</p>
        </div>
        {!decided && (prev.skip ? (
          <div className="card p-5 text-center">
            <p className="font-semibold">오늘은 빠지기로 했어요.</p>
            <Button className="mt-3 w-full" onClick={() => quick({}, '다시 참여해요. 평소 프로필로 협상해요.')}>다시 참여할게요</Button>
          </div>
        ) : (
          <div className="grid grid-cols-3 gap-2">
            <QuickCard icon="🙆" label="아무거나 좋아요" onClick={() => quick({}, '좋아요! 평소 프로필로 협상해요.')} />
            <QuickCard icon="🔁" label="어제처럼" disabled={!history.length}
              onClick={() => quick(Object.fromEntries(Object.entries(history[0] ?? {}).filter(([k]) => !k.startsWith('note'))), '지난번 취향을 그대로 넣었어요.')} />
            <QuickCard icon="🙅" label="오늘 빠져요" onClick={() => quick({ skip: true }, '오늘은 빠질게요.')} />
          </div>))}
        <div className="flex flex-col items-start gap-1 border-t border-line pt-4">
          {!decided && <Button kind="text" className="-ml-4" disabled={busy || people.length < 2} onClick={() => start({ date: meta.today })}>
            {busy ? '협상 준비 중…' : '기다리지 않고 지금 협상하기'}</Button>}
          <TestNegotiation users={users} names={names} onStart={(picked) => start({ users: picked, date: meta.today, force: true })} />
        </div>
      </aside>
    </div>
  )
}

function QuickCard({ icon, label, onClick, disabled }: { icon: string; label: string; onClick: () => void; disabled?: boolean }) {
  return (
    <button onClick={onClick} disabled={disabled}
      className="card flex flex-col items-center gap-2 px-2 py-4 text-sm font-semibold transition hover:-translate-y-0.5 disabled:translate-y-0 disabled:opacity-40">
      <span className="grid size-11 place-items-center rounded-full bg-fill text-2xl" aria-hidden>{icon}</span>{label}
    </button>
  )
}

function TestNegotiation({ users, names, onStart }: { users: User[]; names: Names; onStart: (u: string[]) => void }) {
  const [open, setOpen] = useState(false)
  const [picked, setPicked] = useState(() => users.map((u) => u.id))
  if (!open) return <Button kind="text" className="-ml-4 text-muted" onClick={() => setOpen(true)}>🧪 테스트 협상</Button>
  return (
    <div className="card w-full p-5">
      <p className="font-bold">🧪 테스트 협상</p>
      <p className="text-sm text-muted">오늘 이미 했어도, 고른 사람들로 바로 협상해요.</p>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {users.map((u) => <Chip key={u.id} on={picked.includes(u.id)}
          onClick={() => setPicked((p) => p.includes(u.id) ? p.filter((x) => x !== u.id) : [...p, u.id])}>{names[u.id]}</Chip>)}
      </div>
      <div className="mt-3 flex gap-2">
        <Button disabled={picked.length < 2} onClick={() => onStart(picked)}>테스트 협상 돌리기</Button>
        <Button kind="text" onClick={() => setOpen(false)}>닫기</Button>
      </div>
    </div>
  )
}

// ---------- 내 취향 ----------
export function Prefs({ meta, me, names, day, reload }: { meta: Meta; me: string; names: Names; day: Day; reload: () => void }) {
  const toast = useToast()
  const prev = day.inputs[me] ?? {}
  const [ans, setAns] = useState<Answers>(prev)
  const [more, setMore] = useState(false)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null)
  useEffect(() => setAns(day.inputs[me] ?? {}), [day, me])
  if (prev.skip) return <Empty icon="🙅" title="오늘은 빠지기로 했어요">'오늘' 탭에서 다시 참여할 수 있어요.</Empty>

  const toggle = (qid: string, multi: boolean, o: string) => setAns((a) => {
    const cur = a[qid]
    if (multi) { const list = (cur as string[] | undefined) ?? []; return { ...a, [qid]: list.includes(o) ? list.filter((x) => x !== o) : [...list, o] } }
    return { ...a, [qid]: cur === o ? null : o }
  })
  const save = async () => {
    setBusy(true)
    try {
      const r = await api.saveInput(meta.today, me, ans, true)
      setAns(r.answers)
      setNotice(r.warning ? { ok: false, text: r.warning }
        : r.understood ? { ok: true, text: `한마디를 이렇게 이해했어요: ${r.understood}. 다르면 고쳐서 다시 저장해 주세요.` }
          : r.understood === '' ? { ok: true, text: '한마디에서 고를 만한 취향은 못 찾았어요. 글은 그대로 전달돼요.' } : null)
      toast('저장했어요.')
      reload()
    } catch (e) { toast((e as ApiError).message) } finally { setBusy(false) }
  }
  const q = (id: string) => meta.questions.find((x) => x.id === id)!
  const block = (id: string) => {
    const x = q(id)
    const chosen = ans[id]
    return (
      <fieldset key={id} className="mt-5">
        <legend className="mb-2 font-bold">{id === 'character' ? '오늘만 바꿀 캐릭터' : x.label}</legend>
        <div className="flex flex-wrap gap-1.5">
          {x.options.map((o) => <Chip key={o} on={x.multi ? ((chosen as string[] | undefined) ?? []).includes(o) : chosen === o}
            onClick={() => toggle(id, x.multi, o)}>{o}</Chip>)}
        </div>
      </fieldset>)
  }
  return (
    <div className="card p-7">
      {day.negotiation_id && <p className="mb-4 rounded-2xl bg-brand-soft px-4 py-3 text-sm font-medium text-mine">오늘 협상은 끝났어요. 여기서 고친 건 오늘 결과에 반영되지 않아요.</p>}
      <h1 className="text-2xl font-extrabold tracking-tight">{names[me]}님, 오늘은 뭐가 당기세요?</h1>
      <p className="mt-1 text-muted">고르지 않은 건 평소 프로필대로 해요.</p>
      <label className="mt-5 block font-bold" htmlFor="note">한마디로 말해도 돼요</label>
      <input id="note" value={(ans.note as string) ?? ''} onChange={(e) => setAns({ ...ans, note: e.target.value })}
        placeholder="예: 어제 회식해서 해장하고 싶어요"
        className="mt-2 w-full rounded-xl border-2 border-transparent bg-fill px-4 py-3 outline-none focus:border-brand focus:bg-white" />
      {MAIN.map(block)}
      <button className="mt-6 flex w-full items-center justify-between rounded-2xl bg-fill px-5 py-3.5 font-bold hover:bg-[#E9ECEF]" aria-expanded={more} onClick={() => setMore(!more)}>
        더 자세히 · 양, 피할 음식, 오늘 캐릭터 <span className={`transition ${more ? 'rotate-90' : ''}`}>›</span>
      </button>
      {more && meta.questions.filter((x) => !MAIN.includes(x.id)).map((x) => block(x.id))}
      {notice && <p className={`mt-5 rounded-xl px-4 py-3 text-sm ${notice.ok ? 'bg-[#EAF4EC] text-[#2F5E3A]' : 'bg-[#FDECEA] text-seal'}`}>{notice.text}</p>}
      <Button className="mt-6 w-full py-3.5 text-lg" disabled={busy} onClick={save}>{busy ? '저장 중…' : '저장'}</Button>
    </div>
  )
}

// ---------- 기록 ----------
export function History({ me, names, face }: { me: string; names: Names; face: Record<string, string> }) {
  const [list, setList] = useState<Awaited<ReturnType<typeof api.negotiations>> | null>(null)
  const [pick, setPick] = useState<number | null>(null)
  const { d } = useNegotiation(pick)
  useEffect(() => { api.negotiations().then(setList).catch(() => setList([])) }, [])
  if (pick != null) return (
    <div>
      <Button kind="text" className="-ml-3 mb-2" onClick={() => setPick(null)}>‹ 기록으로</Button>
      {d ? <Transcript d={d} names={names} face={face} me={me} details /> : <p className="py-10 text-center text-muted">불러오는 중…</p>}
    </div>)
  if (!list) return <p className="py-10 text-center text-muted">불러오는 중…</p>
  if (!list.length) return <Empty icon="📜" title="아직 협상 기록이 없어요">매일 협상하면 여기에 식권처럼 쌓여요.</Empty>
  return (
    <div>
      <h1 className="text-2xl font-extrabold tracking-tight">지난 점심</h1>
      <ul className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {list.map((n) => {
          const ctx = parseJSON<{ date?: string; test?: boolean }>(n.context, {})
          const day = ctx.date ?? n.created_at
          return (
            <li key={n.id}><button onClick={() => setPick(n.id)}
              className={`card w-full px-5 py-4 text-left transition hover:-translate-y-0.5 hover:shadow-[0_10px_30px_rgba(16,24,40,.1)] ${n.status === 'failed' ? 'opacity-60' : ''}`}>
              <p className="text-sm text-muted">{dayLabel(day)}{ctx.test && <span className="ml-2 font-semibold text-mine">🧪 테스트</span>}</p>
              <p className={`mt-1 text-lg font-bold ${n.status === 'failed' ? 'text-muted' : ''}`}>{n.restaurant ?? (n.status === 'running' ? '협상 중…' : '결과 없음')}</p>
              <p className="mt-1 text-sm text-muted">{n.status === 'agreed' ? '전원 합의' : n.status === 'decided' ? '중재자 판정' : n.status === 'failed' ? '중간에 멈춤' : '진행 중'} · {n.rounds ?? 0}라운드</p>
            </button></li>)
        })}
      </ul>
    </div>
  )
}

// ---------- 별점 ----------
export function Rate({ me, pending, reload }: { me: string; pending: Pending[]; reload: () => void }) {
  const [menus, setMenus] = useState<Record<string, Menu[]>>({})
  useEffect(() => { api.menus().then(setMenus).catch(() => {}) }, [pending])
  return (
    <div>
      <h1 className="text-2xl font-extrabold tracking-tight">별점</h1>
      {!pending.length && <Empty icon="⭐" title="남길 별점이 없어요">점심을 먹고 나면 여기서 별점을 남겨 주세요. 쌓일수록 추천이 내 입맛에 맞춰져요.</Empty>}
      <div className="mt-4 grid gap-4 lg:grid-cols-2">{pending.map((p) => <RateCard key={p.id} p={p} me={me} known={menus[p.rid] ?? []} done={reload} />)}</div>
      <KnownPlaces me={me} menus={menus} onChange={() => api.menus().then(setMenus)} />
    </div>
  )
}

function Stars({ value, onChange, size = 'text-4xl' }: { value: number; onChange: (v: number) => void; size?: string }) {
  return (
    <div className="flex gap-1" role="radiogroup" aria-label="별점">
      {[1, 2, 3, 4, 5].map((v) => (
        <button key={v} role="radio" aria-checked={value === v} aria-label={`${v}점`} onClick={() => onChange(v)}
          className={`${size} leading-none transition hover:scale-110 ${v <= value ? 'text-brand' : 'text-line'}`}>★</button>))}
    </div>
  )
}

function RateCard({ p, me, known, done }: { p: Pending; me: string; known: Menu[]; done: () => void }) {
  const toast = useToast()
  const [score, setScore] = useState(0)
  const [menu, setMenu] = useState<number | ''>('')
  const [name, setName] = useState('')
  const save = async () => {
    try {
      const id = name.trim() ? (await api.addMenu(p.rid, name.trim(), null, me)).id : menu || null
      await api.saveFeedback(p.id, me, score, id)
      toast('별점을 저장했어요.')
      done()
    } catch (e) { toast((e as ApiError).message) }
  }
  return (
    <div className="card p-6">
      <p className="text-sm text-muted">{dayLabel(p.created_at)}</p>
      <p className="text-xl font-bold">{p.restaurant}</p>
      <div className="mt-3"><Stars value={score} onChange={setScore} /></div>
      <label className="mt-3 block text-sm font-semibold">무엇을 드셨나요? (선택)</label>
      <div className="mt-1 flex flex-wrap gap-1.5">
        {known.map((m) => <Chip key={m.id} on={menu === m.id} onClick={() => setMenu(menu === m.id ? '' : m.id)}>{m.name}</Chip>)}
      </div>
      <input value={name} onChange={(e) => setName(e.target.value)} placeholder={known.length ? '목록에 없으면 직접 입력' : '예: 제육볶음'} maxLength={40}
        className="mt-2 w-full rounded-xl border-2 border-transparent bg-fill px-3 py-2.5 outline-none focus:border-brand focus:bg-white" />
      <Button className="mt-3 w-full" disabled={!score} onClick={save}>별점 저장</Button>
    </div>
  )
}

function KnownPlaces({ me, menus, onChange }: { me: string; menus: Record<string, Menu[]>; onChange: () => void }) {
  const toast = useToast()
  const [all, setAll] = useState<Restaurant[]>([])
  const [q, setQ] = useState('')
  const [rid, setRid] = useState<string | null>(null)
  const [menu, setMenu] = useState('')
  const [price, setPrice] = useState('')
  useEffect(() => { api.restaurants().then((r) => setAll(r.filter((x) => x.is_active))).catch(() => {}) }, [])
  const hits = q.trim() ? all.filter((r) => r.name.includes(q.trim())).slice(0, 6) : []
  const r = all.find((x) => x.id === rid)
  return (
    <Section title="아는 식당 메뉴·휴무 추가">
      <p className="-mt-1 mb-2 text-sm text-muted">먹은 날이 아니어도 괜찮아요. 메뉴판이 쌓이면 추천이 정확해져요.</p>
      <input value={q} onChange={(e) => { setQ(e.target.value); setRid(null) }} placeholder="식당 이름으로 찾기"
        className="w-full rounded-xl border-2 border-transparent bg-fill px-4 py-2.5 outline-none focus:border-brand focus:bg-white" />
      {!r && hits.length > 0 && <ul className="card mt-2 overflow-hidden">{hits.map((h) =>
        <li key={h.id}><button className="w-full px-4 py-2 text-left hover:bg-brand-soft" onClick={() => { setRid(h.id); setQ(h.name) }}>
          <b>{h.name}</b> <span className="text-sm text-muted">{h.category} · {h.walk_min}분</span></button></li>)}</ul>}
      {r && <div className="card mt-3 p-5">
        <p className="text-sm text-muted">등록된 메뉴: {(menus[r.id] ?? []).map((m) => m.name).join(', ') || '없음'}</p>
        <div className="mt-2 flex gap-2">
          <input value={menu} onChange={(e) => setMenu(e.target.value)} placeholder="메뉴" maxLength={40} className="min-w-0 flex-1 rounded-xl border-2 border-transparent bg-fill px-3 py-2.5 outline-none focus:border-brand focus:bg-white" />
          <input value={price} onChange={(e) => setPrice(e.target.value.replace(/\D/g, ''))} placeholder="가격(선택)" inputMode="numeric" className="w-28 rounded-xl border-2 border-transparent bg-fill px-3 py-2.5 outline-none focus:border-brand focus:bg-white" />
          <Button kind="soft" disabled={!menu.trim()} onClick={async () => {
            try { await api.addMenu(r.id, menu.trim(), price ? Number(price) : null, me); toast(`${menu.trim()} 추가했어요.`); setMenu(''); setPrice(''); onChange() }
            catch (e) { toast((e as ApiError).message) }
          }}>추가</Button>
        </div>
        <p className="mt-4 text-sm font-semibold">정기 휴무 <span className="font-normal text-muted">그 요일엔 후보에서 빠져요</span></p>
        <div className="mt-1.5 flex gap-1.5">{[...'월화수목금토일'].map((w, i) => {
          const on = (r.closed_weekdays ?? []).includes(i)
          return <Chip key={w} on={on} onClick={async () => {
            const next = on ? r.closed_weekdays!.filter((x) => x !== i) : [...(r.closed_weekdays ?? []), i]
            await api.setClosedWeekdays(r.id, next)
            setAll((a) => a.map((x) => x.id === r.id ? { ...x, closed_weekdays: next } : x))
            toast('휴무를 저장했어요.')
          }}>{w}</Chip>
        })}</div>
      </div>}
    </Section>
  )
}

// ---------- 프로필 ----------
export function ProfileForm({ meta, uid, onSaved, onCancel }: { meta: Meta; uid: string | null; onSaved: (id: string) => void; onCancel?: () => void }) {
  const toast = useToast()
  const [all, setAll] = useState<Restaurant[]>([])
  const [p, setP] = useState<Profile | null>(null)
  const [name, setName] = useState('')
  const [character, setCharacter] = useState('실속파')
  const [never, setNever] = useState<string[]>([])
  const [cats, setCats] = useState<string[]>([])
  const [tastes, setTastes] = useState<string[]>([])
  const [polar, setPolar] = useState<Record<string, string>>({})
  const [memo, setMemo] = useState('')
  useEffect(() => { api.restaurants().then(setAll).catch(() => {}) }, [])
  useEffect(() => {
    if (!uid) return
    api.profile(uid).then((x) => {
      setP(x); setName(x.name)
      const pr = x.preferences ?? {}, hc = x.hard_constraints ?? {}
      const banned = [...(hc.allergies ?? []), ...(hc.never ?? [])]
      setCharacter(pr.character || meta.default_character[x.negotiation_style])
      setNever(banned.filter((t) => !meta.polarizing.includes(t)))
      setCats(pr.categories ?? [])
      setTastes((pr.tastes ?? []).filter((t) => !meta.polarizing.includes(t)))
      setPolar(Object.fromEntries(meta.polarizing.map((f) => [f, (pr.tastes ?? []).includes(f) ? '좋아요' : banned.includes(f) ? '싫어요' : '모름'])))
      setMemo(Object.values(x.private ?? {}).join(' / '))
    }).catch(() => {})
  }, [uid, meta])
  const tags = useMemo(() => [...new Set(all.flatMap((r) => r.tags))].filter((t) => !meta.polarizing.includes(t) && !['호불호', '저녁'].includes(t)).sort(), [all, meta])
  // 카카오 분류에는 프랜차이즈 이름(BBQ, KFC…)도 섞여 있어, 식당 3곳 이상에 붙은 분류만 고르게 한다
  const categories = useMemo(() => {
    const n = new Map<string, number>()
    for (const r of all) n.set(r.category, (n.get(r.category) ?? 0) + 1)
    return [...n].filter(([, c]) => c >= 3).map(([k]) => k).sort()
  }, [all])
  const flip = (list: string[], set: (v: string[]) => void, v: string) => set(list.includes(v) ? list.filter((x) => x !== v) : [...list, v])
  const save = async () => {
    if (!name.trim()) return toast('이름을 입력해 주세요.')
    const style = meta.characters.find((c) => c.name === character)!.style
    const liked = meta.polarizing.filter((f) => polar[f] === '좋아요')
    const hated = meta.polarizing.filter((f) => polar[f] === '싫어요')
    try {
      const r = await api.saveProfile(p ? uid : null, {
        name: name.trim(), negotiation_style: style, hard_constraints: { allergies: never, never: hated },
        preferences: { categories: cats, tastes: [...tastes, ...liked], character }, private: memo.trim() ? { memo: memo.trim() } : {},
      })
      toast('프로필을 저장했어요.')
      onSaved(r.id)
    } catch (e) { toast((e as ApiError).message) }
  }
  const Group = ({ title, hint, items, list, set }: { title: string; hint?: string; items: string[]; list: string[]; set: (v: string[]) => void }) => (
    <Section title={title} aside={hint && <span className="text-sm text-muted">{hint}</span>}>
      <div className="flex max-h-44 flex-wrap gap-1.5 overflow-y-auto">{items.map((t) => <Chip key={t} on={list.includes(t)} onClick={() => flip(list, set, t)}>{t}</Chip>)}</div>
    </Section>)
  return (
    <div className="card p-7">
      <h1 className="text-2xl font-extrabold tracking-tight">{uid ? '내 프로필' : '새 프로필 만들기'}</h1>
      <p className="mt-1 text-muted">매일 이 프로필로 협상에 참여해요.</p>
      <label className="mt-5 block font-bold" htmlFor="pname">이름</label>
      <input id="pname" value={name} onChange={(e) => setName(e.target.value)} className="mt-2 w-full rounded-xl border-2 border-transparent bg-fill px-4 py-3 outline-none focus:border-brand focus:bg-white" />
      <Section title="내 에이전트 캐릭터" aside={<span className="text-sm text-muted">협상에서 이런 말투로 말해요</span>}>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3" role="radiogroup">
          {meta.characters.map((c) => (
            <button key={c.name} role="radio" aria-checked={character === c.name} onClick={() => setCharacter(c.name)}
              className={`rounded-2xl border-2 px-4 py-3.5 text-left transition ${character === c.name ? 'border-brand bg-brand-soft' : 'border-transparent bg-fill hover:bg-[#E9ECEF]'}`}>
              <p className="font-bold">{c.name} <span className="text-sm font-normal text-muted">{STYLE_WORD[c.style]}</span></p>
              <p className="mt-0.5 text-sm leading-snug text-muted">{c.desc.split('. ')[0]}</p>
            </button>))}
        </div>
      </Section>
      <Group title="절대 못 먹는 것" hint="알레르기 등" items={[...new Set([...categories, ...tags])].sort()} list={never} set={setNever} />
      <Group title="평소 좋아하는 음식" items={categories} list={cats} set={setCats} />
      <Group title="평소 좋아하는 맛·스타일" items={tags} list={tastes} set={setTastes} />
      <Section title="호불호 음식" aside={<span className="text-sm text-muted">싫어요면 후보에서 빠져요</span>}>
        <div className="space-y-2">{meta.polarizing.map((f) => (
          <div key={f} className="flex items-center justify-between rounded-2xl bg-fill px-4 py-2.5">
            <span className="font-semibold">{f}</span>
            <div className="flex gap-1">{['좋아요', '모름', '싫어요'].map((v) => <Chip key={v} on={(polar[f] ?? '모름') === v} onClick={() => setPolar({ ...polar, [f]: v })}>{v}</Chip>)}</div>
          </div>))}</div>
      </Section>
      <Section title="에이전트만 아는 메모" aside={<span className="text-sm text-muted">판단에만 쓰고 말하지 않아요</span>}>
        <textarea value={memo} onChange={(e) => setMemo(e.target.value)} rows={3} className="w-full rounded-xl border-2 border-transparent bg-fill px-4 py-3 outline-none focus:border-brand focus:bg-white" />
      </Section>
      <div className="sticky bottom-4 mt-8 flex gap-2">
        {onCancel && <Button kind="soft" onClick={onCancel}>취소</Button>}
        <Button className="flex-1 py-3.5 text-lg shadow-lg" onClick={save}>저장</Button>
      </div>
    </div>
  )
}
