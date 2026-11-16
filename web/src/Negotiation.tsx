import { useEffect, useMemo, useState } from 'react'
import { api, ApiError, type Badge, type Detail, type Message, type Restaurant, type Whisper } from './api'
import { avatar, categoryIcon, dayLabel, leaderOf, markNames, parseJSON, shortName, standings, STATUS } from './lib'
import { BADGE_LOOK, useTitles } from './Stats'
import { Seal, useToast } from './ui'

type Names = Record<string, string>
const clip = (s: string, n: number) => (s.length > n ? s.slice(0, n) + '…' : s)

function Speech({ text, names, candidates }: { text: string; names: Names; candidates: Record<string, Restaurant> }) {
  const pieces = markNames(text, Object.entries(names).filter(([u]) => u !== 'mediator').map(([, n]) => n),
    Object.values(candidates).map((r) => r.name))
  return <>{pieces.map((p, i) => p.kind
    ? <b key={i} className={p.kind === 'place' ? 'text-mine' : 'text-ink'}>{p.text}</b>
    : <span key={i}>{p.text}</span>)}</>
}

export function CategoryIcon({ category, size = 'md' }: { category: string; size?: 'sm' | 'md' | 'lg' }) {
  const [icon, bg] = categoryIcon(category)
  const dim = { sm: 'size-9 text-lg', md: 'size-11 text-2xl', lg: 'size-16 text-[2.1rem]' }[size]
  return <span aria-hidden className={`grid shrink-0 place-items-center rounded-2xl ${dim}`} style={{ background: bg }}>{icon}</span>
}

/** 그날 점심 결과 카드: 날짜·식당·정해진 방식, 아래에 다른 후보. */
export function Ticket({ d, names }: { d: Detail; names: Names }) {
  const neg = d.negotiation
  const r = d.candidates[neg.result_restaurant_id!]
  const ctx = parseJSON<{ date?: string; backups?: string[]; test?: boolean }>(neg.context, {})
  const backups = (ctx.backups ?? []).map((id) => d.candidates[id]).filter(Boolean)
  const msgs = d.messages.map((m) => parseJSON<Message | null>(m.raw, null)).filter(Boolean) as Message[]
  const judge = neg.status === 'decided' ? msgs.at(-1)?.reason : null
  const conceded = Object.entries(d.concessions).map(([u, p]) => `${names[u] ?? u} +${p}`).join(', ')
  return (
    <article className="card overflow-hidden">
      <div className="p-6">
        <div className="flex items-center gap-2 text-sm text-muted">
          {ctx.test && <b className="text-mine">🧪 테스트 협상</b>}
          <span>{dayLabel(ctx.date ?? neg.created_at)} 점심</span><span aria-hidden>·</span><span>{neg.rounds}라운드</span>
          <span className="ml-auto"><Seal action={neg.status === 'agreed' ? 'agreed' : 'decide'} size="lg" /></span>
        </div>
        <div className="mt-4 flex items-center gap-4">
          <CategoryIcon category={r.category} size="lg" />
          <div className="min-w-0">
            <h2 className="text-[1.9rem] font-extrabold leading-tight tracking-tight">{r.name}</h2>
            <p className="mt-0.5 text-muted">{r.category} · 걸어서 {r.walk_min}분</p>
          </div>
          {r.place_url?.startsWith('http') &&
            <a href={r.place_url} target="_blank" rel="noreferrer"
              className="ml-auto shrink-0 rounded-2xl bg-brand px-5 py-3 font-bold text-white shadow-sm hover:brightness-95">지도 열기</a>}
        </div>
        {judge && <p className="mt-4 rounded-2xl bg-[#FFF8E6] px-4 py-3 text-[.95rem] leading-relaxed text-[#6B4E00]">⚖️ {judge}</p>}
      </div>
      {(backups.length > 0 || conceded) && <div className="border-t border-line bg-[#FAFBFC] px-6 py-4">
        {backups.length > 0 && <>
          <p className="text-sm font-semibold text-muted">여기가 안 되면</p>
          <ol className="mt-2 grid gap-2 sm:grid-cols-2">
            {backups.map((b, i) => (
              <li key={b.id} className="flex items-center gap-3 rounded-2xl bg-white px-3 py-2.5 shadow-[0_1px_2px_rgba(16,24,40,.05)]">
                <CategoryIcon category={b.category} size="sm" />
                <div className="min-w-0"><p className="truncate font-semibold"><span className="mr-1.5 text-muted">{i + 2}</span>{b.name}</p>
                  <p className="text-sm text-muted">{b.category} · {b.walk_min}분</p></div>
                {b.place_url?.startsWith('http') && <a href={b.place_url} target="_blank" rel="noreferrer" className="ml-auto text-sm font-semibold text-mine">지도</a>}
              </li>))}
          </ol>
        </>}
        {conceded && <p className="mt-3 text-xs text-muted">양보 {conceded}</p>}
      </div>}
    </article>
  )
}

/** 라운드 하나: 지금 선두(또는 판정)와 사람들의 발언. 내 대리인은 오른쪽. */
function Round({ rnd, upto, order, names, face, candidates, shortlist, me, details, freshFrom, verdict, whispered, titles }: {
  rnd: number; upto: Message[]; order: string[]; names: Names; face?: Record<string, string>; candidates: Record<string, Restaurant>
  shortlist: string[]; me: string | null; details?: boolean; freshFrom?: number
  whispered?: Set<string> // 이 라운드에 주인의 귓속말을 반영한 사람
  titles?: Record<string, Badge[]> // 그 달 배지 = 칭호
  verdict?: string // 중재자가 정한 식당 (판정으로 끝난 협상의 마지막 라운드): 선두 대신 판정을 보인다
}) {
  const said = new Map(upto.filter((m) => m.round === rnd && m.agent !== 'mediator').map((m) => [m.agent, m]))
  const { pool, backers } = standings(upto, shortlist)
  const lead = leaderOf(pool, backers)
  const top = verdict ?? lead
  return (
    <div className="card p-6">
      <div className="mb-5 flex flex-wrap items-center gap-3">
        <h3 className="text-lg font-extrabold">{rnd}라운드</h3>
        <span role="img" className={`rounded-full px-3 py-1 text-sm font-semibold ${verdict ? 'bg-[#FFF4D6] text-[#9A6B00]' : top ? 'bg-brand-soft text-mine' : 'bg-fill text-muted'}`}
          aria-label={verdict ? `중재자 판정 ${candidates[verdict].name}` : lead ? `지금 선두 ${candidates[lead].name}` : '아직 의견이 갈림'}>
          {verdict ? '판정 · ' : lead ? '선두 · ' : ''}{top ? clip(shortName(candidates[top].name), 10) : '의견이 갈려요'}
        </span>
        <p className="text-sm text-muted">{verdict ? '끝까지 갈려서 중재자가 정했어요' : rnd === 1 ? '각자 가고 싶은 곳을 말해요' : lead ? '이곳에 모이는 중' : ''}</p>
      </div>
      <ul className="space-y-4">
        {order.map((u) => {
          const m = said.get(u)
          const mine = u === me
          const fresh = freshFrom !== undefined && m && upto.indexOf(m) >= freshFrom
          return (
            <li key={u} className={`flex items-start gap-3 ${mine ? 'flex-row-reverse' : ''} ${fresh ? 'pop-in' : ''}`}>
              <span aria-hidden className="grid size-11 shrink-0 place-items-center rounded-full bg-fill text-2xl">{face?.[u] ?? avatar(u, order)}</span>
              <div className={`flex max-w-[80%] flex-col ${mine ? 'items-end' : 'items-start'}`}>
                <div className="mb-1 flex items-center gap-1.5 text-sm">
                  <b className={mine ? 'text-mine' : ''}>{names[u] ?? u}</b>
                  {m && <Seal action={m.action} size="sm" fresh={!!fresh} />}
                  {m && whispered?.has(u) && <span title="주인의 귓속말을 반영했어요" style={{ background: BADGE_LOOK.whisper.bg, color: BADGE_LOOK.whisper.fg }} className="rounded-full px-2 py-0.5 text-[.72rem] font-bold">🤫 귓속말</span>}
                  {m?.persuaded_by && <span title={m.persuaded_by} className="rounded-full bg-[#FDECEC] px-2 py-0.5 text-[.72rem] font-bold text-[#D22E2E]">설득됨</span>}
                </div>
                {titles?.[u]?.length ? <div className={`mb-1 flex flex-wrap gap-1 ${mine ? 'justify-end' : ''}`}>
                  {titles[u].map((b) => <span key={b.key} title={`이달의 ${b.title} (${b.desc})`}
                    style={{ background: BADGE_LOOK[b.key]?.bg, color: BADGE_LOOK[b.key]?.fg }}
                    className="rounded-full px-2 py-0.5 text-[.7rem] font-bold">{b.emoji} {b.title}</span>)}
                </div> : null}
                {m ? (
                  <div className={`rounded-3xl px-4 py-3 leading-relaxed ${mine ? 'rounded-tr-md bg-[#FFF1E8]' : 'rounded-tl-md bg-fill'}`}>
                    {!m.reason.includes(shortName(candidates[m.target_restaurant_id].name)) &&
                      <b className="text-mine">{shortName(candidates[m.target_restaurant_id].name)}{m.action === 'object' || m.action === 'veto' ? ' 말고, ' : ' '}</b>}
                    <Speech text={m.reason} names={names} candidates={candidates} />
                    {details && <Extra m={m} names={names} />}
                  </div>
                ) : (
                  <div className="rounded-3xl bg-fill px-4 py-3 text-muted"><span className="typing">생각 중<span /><span /><span /></span></div>
                )}
              </div>
            </li>)
        })}
      </ul>
    </div>
  )
}

/** 진행 중인 협상에서 내 에이전트에게 귓속말. 협상은 기다리지 않고, 다음 내 차례에 한 번 반영된다. */
function WhisperBox({ nid, waiting }: { nid: number; waiting: number }) {
  const toast = useToast()
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const send = async (kind: Whisper['kind'], body?: string) => {
    setBusy(true)
    try {
      await api.whisper(nid, kind, body)
      setText('')
      toast('귓속말을 보냈어요. 다음 내 차례에 반영돼요.')
    } catch (e) { toast((e as ApiError).message) } finally { setBusy(false) }
  }
  const { bg, fg } = BADGE_LOOK.whisper
  const quick = (kind: Whisper['kind'], icon: string, label: string) => (
    <button type="button" disabled={busy} onClick={() => send(kind)} style={{ color: fg, borderColor: fg + '40' }}
      className="rounded-full border bg-white px-4 py-2 text-sm font-bold transition hover:brightness-95 disabled:opacity-50">
      <span aria-hidden className="mr-1">{icon}</span>{label}</button>)
  return (
    <div className="card overflow-hidden">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 px-5 py-3" style={{ background: bg }}>
        <span aria-hidden className="text-xl">🤫</span>
        <p className="font-bold" style={{ color: fg }}>내 에이전트에게 귓속말</p>
        <p className="ml-auto text-xs" style={{ color: fg, opacity: 0.85 }}>
          다음 내 차례에 한 번 반영돼요 · 내용은 나만 봐요{waiting > 0 && ` · 기다리는 귓속말 ${waiting}개`}</p>
      </div>
      <div className="p-4">
        <div className="flex flex-wrap gap-2">{quick('concede', '🕊️', '양보해도 돼')}{quick('hold', '🪨', '끝까지 버텨')}</div>
        <form className="mt-3 flex items-center gap-2 rounded-full bg-fill py-1.5 pl-4 pr-1.5 focus-within:ring-2"
          style={{ ['--tw-ring-color' as string]: fg }} onSubmit={(e) => { e.preventDefault(); if (text.trim()) send('text', text.trim()) }}>
          <input value={text} onChange={(e) => setText(e.target.value)} maxLength={100} aria-label="귓속말 내용"
            placeholder="예: 민호님한테 우동 있다고 말해 줘" className="min-w-0 flex-1 bg-transparent py-1.5 outline-none" />
          <button disabled={busy || !text.trim()} style={busy || !text.trim() ? undefined : { background: fg }}
            className="rounded-full bg-line px-4 py-2 text-sm font-bold text-white transition disabled:text-muted">보내기</button>
        </form>
      </div>
    </div>
  )
}

function Extra({ m, names }: { m: Message; names: Names }) {
  const args = m.arguments.map((a) => a.kind === 'menu' ? `${names[a.to ?? ''] ?? a.to}님 → ${a.menu}` : a.kind === 'fairness' ? '양보 이력' : '다 같이 무난')
  return (
    <div className="mt-1.5 flex flex-wrap gap-1 text-[.72rem] text-muted">
      {m.score != null && <span>예상 만족도 {m.score.toFixed(1)}</span>}
      {args.map((t) => <span key={t} className="rounded-full border border-line px-1.5">{t}</span>)}
      {m.concession && <span>조건: {m.concession}</span>}
      {m.persuaded_by && <span className="text-seal">설득됨 · {m.persuaded_by.replaceAll('; ', ' / ')}</span>}
    </div>
  )
}

/** 협상 하나: 결과(식권) → 마지막 라운드 → 지난 라운드는 접힘. details면 점수·근거·토큰까지. */
export function Transcript({ d, names, face, me, details = false, freshFrom }: {
  d: Detail; names: Names; face?: Record<string, string>; me: string | null; details?: boolean; freshFrom?: number
}) {
  const neg = d.negotiation
  const order = parseJSON<string[]>(neg.participants, [])
  const shortlist = parseJSON<{ shortlist?: string[] }>(neg.context, {}).shortlist ?? []
  const msgs = useMemo(() => d.messages.map((m) => parseJSON<Message | null>(m.raw, null)).filter(Boolean) as Message[], [d.messages])
  const rounds = [...new Set(msgs.filter((m) => m.agent !== 'mediator').map((m) => m.round))].sort((a, b) => a - b)
  const last = rounds.at(-1)
  const judge = msgs.find((m) => m.agent === 'mediator')
  const whispers = d.whispers ?? []
  const titles = useTitles((parseJSON<{ date?: string }>(neg.context, {}).date ?? neg.created_at).slice(0, 7))
  const round = (r: number) => (
    <Round rnd={r} upto={msgs.filter((m) => m.round <= r)} order={order} names={names} face={face} candidates={d.candidates}
      shortlist={shortlist} me={me} details={details} freshFrom={r === last ? freshFrom : undefined}
      whispered={new Set(whispers.filter((w) => w.round === r).map((w) => w.user_id))} titles={titles}
      verdict={r === last && neg.status === 'decided' ? neg.result_restaurant_id ?? undefined : undefined} />)
  return (
    <div className="space-y-4">
      {neg.result_restaurant_id && <Ticket d={d} names={names} />}
      {neg.status === 'failed' && <p className="card px-6 py-4 font-semibold text-seal">이 협상은 중간에 멈췄어요.</p>}
      {last !== undefined && round(last)}
      {neg.status === 'running' && me && order.includes(me) &&
        <WhisperBox nid={neg.id} waiting={whispers.filter((w) => w.user_id === me && w.round == null).length} />}
      {judge && <div className="card px-6 py-4 leading-relaxed">
        <p className="mb-1 text-sm font-bold text-[#9A6B00]">⚖️ 중재자: {d.candidates[judge.target_restaurant_id].name}</p>
        <Speech text={judge.reason} names={names} candidates={d.candidates} /></div>}
      {rounds.slice(0, -1).reverse().map((r) => (
        <details key={r} className="group card">
          <summary className="flex cursor-pointer list-none items-center justify-between px-6 py-4 font-bold">
            {r}라운드 다시 보기<span className="text-muted transition group-open:rotate-90">›</span></summary>
          <div className="[&>.card]:shadow-none">{round(r)}</div>
        </details>))}
      <Candidates d={d} shortlist={shortlist} />
      {details && <>
        <Predictions d={d} names={names} />
        <p className="text-xs text-muted">LLM {neg.llm_models} · 프롬프트 {neg.prompt_version} · 예측 {neg.predictor_version} · 총 토큰 {neg.total_tokens}</p>
      </>}
    </div>
  )
}

function Candidates({ d, shortlist }: { d: Detail; shortlist: string[] }) {
  return (
    <details className="group card">
      <summary className="flex cursor-pointer list-none items-center justify-between px-6 py-4 font-bold">후보 식당 {Object.keys(d.candidates).length}곳<span className="text-muted transition group-open:rotate-90">›</span></summary>
      <ul className="grid gap-3 px-6 pb-6 sm:grid-cols-2 lg:grid-cols-3">
        {Object.values(d.candidates).map((r) => (
          <li key={r.id} className={`flex gap-3 rounded-2xl p-3 ${shortlist.includes(r.id) ? 'bg-brand-soft' : 'bg-fill'}`}>
            <CategoryIcon category={r.category} size="sm" />
            <div className="min-w-0"><p className="truncate font-semibold">{r.name}</p>
              <p className="text-sm text-muted">{r.category} · {r.walk_min}분</p>
              <p className="mt-1 flex flex-wrap gap-1">{r.tags.slice(0, 4).map((t) => <span key={t} className="rounded-full bg-white px-2 text-xs text-muted">{t}</span>)}</p></div>
          </li>))}
      </ul>
    </details>
  )
}

function Predictions({ d, names }: { d: Detail; names: Names }) {
  const users = [...new Set(d.predictions.map(([u]) => u))]
  const score = new Map(d.predictions.map(([u, r, s]) => [`${u}|${r}`, s]))
  return (
    <details className="group card">
      <summary className="flex cursor-pointer list-none items-center justify-between px-6 py-4 font-bold">사람별 예상 만족도 (1~5)<span className="text-muted transition group-open:rotate-90">›</span></summary>
      <div className="overflow-x-auto px-6 pb-6">
        <table className="w-full text-sm">
          <thead><tr><th />{Object.values(d.candidates).map((r) => <th key={r.id} className="px-2 text-left font-semibold">{shortName(r.name)}</th>)}</tr></thead>
          <tbody>{users.map((u) => <tr key={u} className="border-t border-line"><td className="py-1 font-semibold">{names[u] ?? u}</td>
            {Object.keys(d.candidates).map((r) => <td key={r} className="px-2 tabular-nums">{score.get(`${u}|${r}`)?.toFixed(2) ?? '-'}</td>)}</tr>)}</tbody>
        </table>
      </div>
    </details>
  )
}

/** 진행 중인 협상을 실시간으로: API의 SSE로 발언을 받아 붙이고, 끝나면 전체를 다시 읽는다. */
export function useNegotiation(nid: number | null) {
  const [d, setD] = useState<Detail | null>(null)
  const [fresh, setFresh] = useState<number | undefined>()
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (nid == null) return
    let alive = true
    const load = () => api.detail(nid).then((x) => alive && setD(x)).catch((e) => alive && setError(e.message))
    load()
    const es = new EventSource(api.eventsUrl(nid))
    es.addEventListener('message', load)
    es.addEventListener('done', () => { es.close(); load() })
    es.onerror = () => load() // 연결이 끊기면(API 재시작 등) 지금까지를 다시 읽고, 브라우저가 알아서 다시 연결한다
    return () => { alive = false; es.close() }
  }, [nid])
  // 처음 읽은 발언까지는 그대로, 그 뒤에 들어오는 발언만 올라오는 효과를 준다
  useEffect(() => { if (d) setFresh((f) => f ?? d.messages.length) }, [d])
  return { d, error, fresh }
}

export const statusLabel = (s: string) => STATUS[s] ?? '진행 중'
