import { useEffect, useMemo, useState } from 'react'
import { api, type Detail, type Message, type Restaurant } from './api'
import { avatar, dayLabel, leaderOf, markNames, parseJSON, shortName, standings, STATUS } from './lib'
import { Seal } from './ui'

type Names = Record<string, string>
const clip = (s: string, n: number) => (s.length > n ? s.slice(0, n) + '…' : s)

function Speech({ text, names, candidates, mine }: { text: string; names: Names; candidates: Record<string, Restaurant>; mine?: boolean }) {
  const pieces = markNames(text, Object.entries(names).filter(([u]) => u !== 'mediator').map(([, n]) => n),
    Object.values(candidates).map((r) => r.name))
  return <>{pieces.map((p, i) => p.kind
    ? <b key={i} className={mine ? 'text-white' : p.kind === 'place' ? 'text-mine' : 'text-ink'}>{p.text}</b>
    : <span key={i}>{p.text}</span>)}</>
}

/** 그날 점심을 식권 한 장으로: 날짜·식당·정해진 방식(도장), 절취선 아래에 다른 후보. */
export function Ticket({ d, names }: { d: Detail; names: Names }) {
  const neg = d.negotiation
  const r = d.candidates[neg.result_restaurant_id!]
  const ctx = parseJSON<{ date?: string; backups?: string[]; test?: boolean }>(neg.context, {})
  const backups = (ctx.backups ?? []).map((id) => d.candidates[id]).filter(Boolean)
  const msgs = d.messages.map((m) => parseJSON<Message | null>(m.raw, null)).filter(Boolean) as Message[]
  const judge = neg.status === 'decided' ? msgs.at(-1)?.reason : null
  const conceded = Object.entries(d.concessions).map(([u, p]) => `${names[u] ?? u} +${p}`).join(', ')
  return (
    <article className="overflow-hidden rounded-2xl border-2 border-ink bg-sheet shadow-[5px_5px_0_rgba(42,36,32,.1)]">
      <div className="relative bg-[#FFF2E8] px-5 pb-4 pt-4 pr-24">
        <p className="text-sm text-muted">{ctx.test && <b className="mr-1.5 text-mine">🧪 테스트 협상</b>}{dayLabel(ctx.date ?? neg.created_at)} 점심 · {neg.rounds}라운드</p>
        <h2 className="mt-1 font-print text-[2rem] leading-tight">{r.name}</h2>
        <p className="mt-1.5 flex flex-wrap items-center gap-2 text-[#4A423C]">
          {r.category} · 도보 {r.walk_min}분
          {r.place_url?.startsWith('http') &&
            <a href={r.place_url} target="_blank" rel="noreferrer"
              className="rounded-full bg-brand px-3 py-0.5 text-sm font-bold text-white">지도 열기</a>}
        </p>
        {judge && <p className="mt-2.5 text-[.92rem] leading-relaxed text-[#4A423C]">⚖️ {judge}</p>}
        <div className="absolute right-5 top-4"><Seal action={neg.status === 'agreed' ? 'agreed' : 'decide'} size="lg" fresh /></div>
      </div>
      {backups.length > 0 && <div className="perforation" />}
      <div className="px-5 pb-4 pt-3 text-[.94rem]">
        {backups.length > 0 && <>
          <p className="text-sm text-muted">여기가 안 되면</p>
          <ol className="mt-1 space-y-1">
            {backups.map((b, i) => (
              <li key={b.id} className="flex items-baseline gap-2">
                <span className="text-sm text-muted">{i + 2}</span><b>{b.name}</b>
                <span className="text-sm text-muted">{b.category} · {b.walk_min}분</span>
                {b.place_url?.startsWith('http') && <a href={b.place_url} target="_blank" rel="noreferrer" className="ml-auto text-sm text-mine underline underline-offset-2">지도</a>}
              </li>))}
          </ol>
        </>}
        {conceded && <p className="mt-2.5 text-xs text-muted">양보 {conceded}</p>}
      </div>
    </article>
  )
}

/** 라운드 하나: 탁자(지금 선두)와 둘러앉은 사람들의 발언. 내 대리인은 오른쪽. */
function Round({ rnd, upto, order, names, face, candidates, shortlist, me, details, freshFrom, verdict }: {
  rnd: number; upto: Message[]; order: string[]; names: Names; face?: Record<string, string>; candidates: Record<string, Restaurant>
  shortlist: string[]; me: string | null; details?: boolean; freshFrom?: number
  verdict?: string // 중재자가 정한 식당 (판정으로 끝난 협상의 마지막 라운드): 탁자에 선두 대신 판정을 보인다
}) {
  const said = new Map(upto.filter((m) => m.round === rnd && m.agent !== 'mediator').map((m) => [m.agent, m]))
  const { pool, backers } = standings(upto, shortlist)
  const lead = leaderOf(pool, backers)
  return (
    <div className="rounded-2xl border-2 border-ink bg-sheet p-4 shadow-[4px_4px_0_rgba(42,36,32,.08)]">
      <div className="mb-3 flex items-center gap-3">
        <span className="rounded-md bg-ink px-2.5 py-1 text-sm font-extrabold text-white">{rnd}라운드</span>
        <div className="wood grid size-[4.6rem] shrink-0 place-content-center rounded-full px-1 text-center text-[.66rem] leading-tight text-white" role="img"
          aria-label={verdict ? `중재자 판정 ${candidates[verdict].name}` : lead ? `지금 선두 ${candidates[lead].name}` : '아직 의견이 갈림'}>
          {verdict ? <><span className="opacity-90">판정</span><b className="text-[.74rem]">{clip(shortName(candidates[verdict].name), 5)}</b></>
            : lead ? <><span className="opacity-90">선두</span><b className="text-[.74rem]">{clip(shortName(candidates[lead].name), 5)}</b></> : '갈려요'}
        </div>
        <p className="text-sm text-muted">{verdict ? `끝까지 갈려서 중재자가 ${candidates[verdict].name}(으)로 정했어요`
          : rnd === 1 ? '각자 가고 싶은 곳을 말해요' : lead ? `${candidates[lead].name}에 모이는 중` : '의견이 갈려요'}</p>
      </div>
      <ul className="space-y-3">
        {order.map((u) => {
          const m = said.get(u)
          const mine = u === me
          const fresh = freshFrom !== undefined && m && upto.indexOf(m) >= freshFrom
          return (
            <li key={u} className={`flex items-start gap-2.5 ${mine ? 'flex-row-reverse' : ''} ${fresh ? 'pop-in' : ''}`}>
              <div className="w-12 shrink-0 text-center">
                <div className="text-[2rem] leading-none drop-shadow-[0_2px_0_rgba(0,0,0,.12)]" aria-hidden>{face?.[u] ?? avatar(u, order)}</div>
                <div className={`mt-0.5 text-xs font-bold ${mine ? 'text-mine' : ''}`}>{names[u] ?? u}</div>
                {m?.persuaded_by && <span title={m.persuaded_by} className="mt-0.5 inline-block rounded-full bg-seal px-1.5 text-[.62rem] font-bold text-white">설득됨</span>}
              </div>
              {m ? (
                <div className={`relative max-w-[85%] rounded-2xl border-2 px-3.5 py-2.5 pr-11 leading-relaxed ${mine
                  ? 'rounded-tr-sm border-mine bg-mine text-white' : 'rounded-tl-sm border-ink bg-sheet'}`}>
                  {m.action === 'object' || m.action === 'veto'
                    ? !m.reason.includes(shortName(candidates[m.target_restaurant_id].name)) && <b className={mine ? '' : 'text-mine'}>{shortName(candidates[m.target_restaurant_id].name)} 말고, </b>
                    : !m.reason.includes(shortName(candidates[m.target_restaurant_id].name)) && <b className={mine ? '' : 'text-mine'}>{shortName(candidates[m.target_restaurant_id].name)} </b>}
                  <Speech text={m.reason} names={names} candidates={candidates} mine={mine} />
                  {details && <Extra m={m} names={names} mine={mine} />}
                  <div className="absolute -right-2 -top-3"><Seal action={m.action} size="sm" fresh={!!fresh} /></div>
                </div>
              ) : (
                <div className="rounded-2xl border-2 border-dashed border-line px-4 py-2 text-muted"><span className="typing">생각 중<span /><span /><span /></span></div>
              )}
            </li>)
        })}
      </ul>
    </div>
  )
}

function Extra({ m, names, mine }: { m: Message; names: Names; mine: boolean }) {
  const args = m.arguments.map((a) => a.kind === 'menu' ? `${names[a.to ?? ''] ?? a.to}님 → ${a.menu}` : a.kind === 'fairness' ? '양보 이력' : '다 같이 무난')
  return (
    <div className={`mt-1.5 flex flex-wrap gap-1 text-[.72rem] ${mine ? 'text-white/85' : 'text-muted'}`}>
      {m.score != null && <span>예상 만족도 {m.score.toFixed(1)}</span>}
      {args.map((t) => <span key={t} className={`rounded-full border px-1.5 ${mine ? 'border-white/40' : 'border-line'}`}>{t}</span>)}
      {m.concession && <span>조건: {m.concession}</span>}
      {m.persuaded_by && <span className={mine ? '' : 'text-seal'}>설득됨 · {m.persuaded_by.replaceAll('; ', ' / ')}</span>}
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
  const round = (r: number) => (
    <Round rnd={r} upto={msgs.filter((m) => m.round <= r)} order={order} names={names} face={face} candidates={d.candidates}
      shortlist={shortlist} me={me} details={details} freshFrom={r === last ? freshFrom : undefined}
      verdict={r === last && neg.status === 'decided' ? neg.result_restaurant_id ?? undefined : undefined} />)
  return (
    <div className="space-y-3">
      {neg.result_restaurant_id && <Ticket d={d} names={names} />}
      {neg.status === 'failed' && <p className="rounded-xl bg-[#FDECEA] px-4 py-3 text-seal">이 협상은 중간에 멈췄어요.</p>}
      {last !== undefined && round(last)}
      {judge && <div className="rounded-xl border border-[#E6D3A3] bg-[#FFFBEF] px-4 py-3 text-center leading-relaxed">
        <p className="text-sm font-bold text-gold">⚖️ 중재자: {d.candidates[judge.target_restaurant_id].name}</p>
        <Speech text={judge.reason} names={names} candidates={d.candidates} /></div>}
      {rounds.slice(0, -1).reverse().map((r) => (
        <details key={r} className="group rounded-xl border border-line bg-sheet">
          <summary className="cursor-pointer list-none px-4 py-3 font-bold marker:hidden">
            <span className="mr-2 inline-block transition group-open:rotate-90">›</span>{r}라운드 다시 보기</summary>
          <div className="px-2 pb-2">{round(r)}</div>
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
    <details className="group rounded-xl border border-line bg-sheet">
      <summary className="cursor-pointer list-none px-4 py-3 font-bold"><span className="mr-2 inline-block transition group-open:rotate-90">›</span>후보 식당 {Object.keys(d.candidates).length}곳</summary>
      <ul className="grid gap-2 px-3 pb-3 sm:grid-cols-2">
        {Object.values(d.candidates).map((r) => (
          <li key={r.id} className={`rounded-xl border-2 bg-sheet px-3 py-2 ${shortlist.includes(r.id) ? 'border-brand' : 'border-line'}`}>
            <b>{r.name}</b>
            <p className="text-sm text-muted">{r.category} · 도보 {r.walk_min}분</p>
            <p className="mt-1 flex flex-wrap gap-1">{r.tags.slice(0, 6).map((t) => <span key={t} className="rounded-full bg-brand-soft px-2 text-xs">{t}</span>)}</p>
          </li>))}
      </ul>
    </details>
  )
}

function Predictions({ d, names }: { d: Detail; names: Names }) {
  const users = [...new Set(d.predictions.map(([u]) => u))]
  const score = new Map(d.predictions.map(([u, r, s]) => [`${u}|${r}`, s]))
  return (
    <details className="rounded-xl border border-line bg-sheet">
      <summary className="cursor-pointer px-4 py-3 font-bold">사람별 예상 만족도 (1~5)</summary>
      <div className="overflow-x-auto px-3 pb-3">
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
    es.onerror = () => es.close()
    return () => { alive = false; es.close() }
  }, [nid])
  // 처음 읽은 발언까지는 그대로, 그 뒤에 들어오는 발언만 올라오는 효과를 준다
  useEffect(() => { if (d) setFresh((f) => f ?? d.messages.length) }, [d])
  return { d, error, fresh }
}

export const statusLabel = (s: string) => STATUS[s] ?? '진행 중'
