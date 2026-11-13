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

/** 팀 기록: 이번 달 배지, 명대사, 자주 간 식당, 정한 방식, 주별 팀 평균 별점. 실제 협상만 센다. */
export function TeamStats({ meta, names, face }: { meta: Meta; names: Names; face: Record<string, string> }) {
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
    <div className="max-w-4xl space-y-5">
      <div className="flex items-center gap-3">
        <button onClick={() => setMonth(shiftMonth(month, -1))} aria-label="지난달" className="rounded-full px-3 py-1 text-xl text-muted hover:bg-fill">‹</button>
        <h2 className="text-2xl font-extrabold">{monthLabel(month)} 팀 기록</h2>
        <button onClick={() => setMonth(shiftMonth(month, 1))} disabled={month >= thisMonth} aria-label="다음달"
          className="rounded-full px-3 py-1 text-xl text-muted hover:bg-fill disabled:opacity-30">›</button>
      </div>
      {error && <p className="text-seal">{error}</p>}
      {!s ? <p className="py-10 text-center text-muted">불러오는 중…</p>
        : s.negotiations === 0 ? <Empty icon="📭" title="이 달에는 함께 정한 점심이 없어요">점심을 정하면 배지와 기록이 여기에 쌓여요.</Empty>
          : <Body s={s} names={names} face={face} />}
    </div>
  )
}

function Body({ s, names, face }: { s: Stats; names: Names; face: Record<string, string> }) {
  const top = Math.max(...s.weekly.map((w) => w.avg), 5)
  return <>
    {s.quote && (
      <figure className="card p-6">
        <figcaption className="text-sm font-semibold text-muted">{weekLabel(s.quote.week)} 명대사</figcaption>
        <blockquote className="mt-2 text-xl font-bold leading-relaxed">“{s.quote.reason}”</blockquote>
        <p className="mt-2 text-sm text-muted">— {face[s.quote.agent] ?? ''} {s.quote.name}{s.quote.why ? ` · ${s.quote.why}` : ''}</p>
      </figure>)}

    <section className="card p-6">
      <h3 className="font-bold">이달의 배지</h3>
      <ul className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {s.badges.map((b) => (
          <li key={b.key} className="flex items-center gap-3 rounded-2xl bg-fill px-4 py-3">
            <span aria-hidden className="text-3xl">{b.emoji}</span>
            <div className="min-w-0">
              <p className="font-bold">{b.title}</p>
              <p className="truncate text-sm text-muted">{face[b.user_id] ?? ''} {names[b.user_id] ?? b.user_id} · {b.desc} {b.count % 1 ? b.count.toFixed(1) : b.count}</p>
            </div>
          </li>))}
      </ul>
    </section>

    <div className="grid gap-5 md:grid-cols-2">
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
