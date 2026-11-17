import { useEffect, useState } from 'react'
import { api, type Badge, type Meta, type Stats } from './api'
import { Empty } from './ui'

type Names = Record<string, string>

const titleCache = new Map<string, Promise<Record<string, Badge[]>>>()

/** 그 달 배지를 사람별 칭호로 (협상 대화에서 이름 밑에). 달마다 한 번만 부른다. 실패하면 칭호 없이. */
export function useTitles(month: string | undefined) {
  const [titles, setTitles] = useState<Record<string, Badge[]>>({})
  useEffect(() => {
    if (!month) return
    let alive = true
    if (!titleCache.has(month)) {
      titleCache.set(month, api.stats(month).then((s) => {
        const by: Record<string, Badge[]> = {}
        for (const b of s.badges) (by[b.user_id] ??= []).push(b)
        return by
      }).catch(() => { titleCache.delete(month); return {} }))
    }
    titleCache.get(month)!.then((t) => alive && setTitles(t))
    return () => { alive = false }
  }, [month])
  return titles
}

const shiftMonth = (month: string, by: number) => {
  const [y, m] = month.split('-').map(Number)
  const d = new Date(y, m - 1 + by, 1)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}
const monthLabel = (month: string) => `${Number(month.slice(0, 4))}년 ${Number(month.slice(5))}월`
const weekLabel = (week: string) => `${Number(week.slice(5, 7))}/${Number(week.slice(8))} 주`

/** 배지마다 고유 색: 팀 기록 카드와 대화의 칭호가 같은 색을 쓴다. */
export const BADGE_LOOK: Record<string, { bg: string; fg: string }> = {
  concede: { bg: '#E7F6EC', fg: '#1D7443' },
  persuade: { bg: '#E3F4F6', fg: '#0D6E76' },
  stubborn: { bg: '#ECEEF2', fg: '#454C5A' },
  wish: { bg: '#FFECEE', fg: '#B8233A' },
  whisper: { bg: '#EFEEFF', fg: '#4A43B5' },
}
const look = (key: string) => BADGE_LOOK[key] ?? { bg: '#F1F3F5', fg: '#333D4B' }
const count = (n: number) => (n % 1 ? n.toFixed(1) : String(n))

/** 팀 기록: 이번 달 배지, 명대사, 자주 간 식당, 정한 방식, 주별 팀 평균 별점. 실제 협상만 센다. */
export function TeamStats({ meta, me, names, face }: { meta: Meta; me?: string; names: Names; face: Record<string, string> }) {
  const thisMonth = meta.today.slice(0, 7)
  const [month, setMonth] = useState(thisMonth)
  const [s, setS] = useState<Stats | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    setS(null)
    api.stats(month).then((x) => alive && setS(x)).catch((e) => alive && setError(e.message))
    return () => { alive = false }
  }, [month])

  return (
    <div className="space-y-5">
      <div className="flex items-center gap-3">
        <button onClick={() => setMonth(shiftMonth(month, -1))} aria-label="지난달" className="rounded-full px-3 py-1 text-xl text-muted hover:bg-fill">‹</button>
        <h2 className="text-2xl font-extrabold">{monthLabel(month)} 팀 기록</h2>
        <button onClick={() => setMonth(shiftMonth(month, 1))} disabled={month >= thisMonth} aria-label="다음달"
          className="rounded-full px-3 py-1 text-xl text-muted hover:bg-fill disabled:opacity-30">›</button>
      </div>
      {error && <p className="text-seal">{error}</p>}
      {!s ? <p className="py-10 text-center text-muted">불러오는 중…</p>
        : s.negotiations === 0 ? <Empty icon="📭" title="이 달에는 함께 정한 점심이 없어요">점심을 정하면 배지와 기록이 여기에 쌓여요.</Empty>
          : <Body s={s} me={me} names={names} face={face} />}
    </div>
  )
}

function Body({ s, me, names, face }: { s: Stats; me?: string; names: Names; face: Record<string, string> }) {
  const top = Math.max(...s.weekly.map((w) => w.avg), 5)
  return <>
    <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
      <section className="card p-6">
        <h3 className="font-bold">이달의 배지</h3>
        <ul className="mt-4 grid gap-3 sm:grid-cols-2">
          {s.badges.map((b) => {
            const { bg, fg } = look(b.key)
            const mine = b.user_id === me
            return (
              <li key={b.key} className="relative rounded-2xl p-4" style={{ background: bg, outline: mine ? `2px solid ${fg}` : undefined, outlineOffset: 2 }}>
                {mine && <span className="absolute right-3 top-3 rounded-full bg-white px-2 py-0.5 text-[.7rem] font-bold" style={{ color: fg }}>내 배지</span>}
                <div className="flex items-center gap-2">
                  <span aria-hidden className="text-3xl">{b.emoji}</span>
                  <div><p className="text-lg font-extrabold leading-tight" style={{ color: fg }}>{b.title}</p>
                    <p className="text-xs" style={{ color: fg, opacity: 0.8 }}>{b.desc}</p></div>
                </div>
                <div className="mt-3 flex items-center gap-2.5">
                  <span aria-hidden className="grid size-10 place-items-center rounded-full bg-white text-2xl">{face[b.user_id] ?? '🙂'}</span>
                  <b className="min-w-0 flex-1 truncate text-ink">{names[b.user_id] ?? b.user_id}</b>
                  <span className="text-2xl font-extrabold tabular-nums" style={{ color: fg }}>{count(b.count)}</span>
                </div>
              </li>)
          })}
        </ul>
      </section>

      <div className="space-y-5">
        {s.quote && (
          <figure className="card p-6">
            <figcaption className="text-sm font-semibold text-muted">{weekLabel(s.quote.week)} 명대사</figcaption>
            <blockquote className="mt-2 text-xl font-bold leading-relaxed">“{s.quote.reason}”</blockquote>
            <p className="mt-2 text-sm text-muted">— {face[s.quote.agent] ?? ''} {s.quote.name}{s.quote.why ? ` · ${s.quote.why}` : ''}</p>
          </figure>)}
        <section className="card p-6">
          <h3 className="font-bold">자주 간 곳</h3>
          <ol className="mt-3 space-y-2">
            {s.places.map((p, i) => (
              <li key={p.name} className="flex items-center gap-3"><span className="w-5 font-bold text-muted">{i + 1}</span>
                <span className="min-w-0 flex-1 truncate font-semibold">{p.name}</span><span className="text-muted">{p.count}번</span></li>))}
          </ol>
        </section>
        <section className="card p-6">
          <h3 className="font-bold">정한 방식</h3>
          <p className="mt-3 text-lg"><b>{s.negotiations}번</b> 중 모두 합의 <b>{s.agreed}</b> · 중재자 판정 <b>{s.decided}</b></p>
          {s.avg_rounds != null && <p className="mt-1 text-muted">평균 {s.avg_rounds}라운드 만에 정했어요</p>}
        </section>
      </div>
    </div>

    {s.weekly.length > 0 && (
      <section className="card p-6">
        <h3 className="font-bold">주별 팀 평균 별점</h3>
        <ul className="mt-4 space-y-2">
          {s.weekly.map((w) => (
            <li key={w.week} className="flex items-center gap-3 text-sm">
              <span className="w-16 shrink-0 text-muted">{weekLabel(w.week)}</span>
              <span className="h-3 flex-1 rounded-full bg-fill"><span className="block h-3 rounded-full bg-brand" style={{ width: `${(w.avg / top) * 100}%` }} /></span>
              <span className="w-24 shrink-0 tabular-nums">★ {w.avg.toFixed(2)} <span className="text-muted">({w.ratings})</span></span>
            </li>))}
        </ul>
      </section>)}
  </>
}
