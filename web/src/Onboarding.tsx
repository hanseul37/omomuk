import { useEffect, useState } from 'react'
import { api, ApiError, starter, type Meta, type Team, type User } from './api'
import { Button, useToast } from './ui'

const input = 'mt-2 w-full rounded-xl border-2 border-transparent bg-fill px-4 py-3 outline-none focus:border-brand focus:bg-white'

function Hero({ title, sub }: { title: string; sub: string }) {
  return (
    <div className="text-center">
      <div className="mx-auto grid size-20 place-content-center rounded-3xl bg-gradient-to-br from-[#FFB27D] to-brand text-4xl shadow-[0_8px_24px_rgba(255,107,44,.3)]" aria-hidden>🍱</div>
      <h1 className="mt-6 text-2xl font-extrabold tracking-tight">{title}</h1>
      <p className="mt-1 text-muted">{sub}</p>
    </div>
  )
}

// ---------- 로그인 ----------
export function Login({ meta, onDone }: { meta: Meta; onDone: () => void }) {
  const toast = useToast()
  const [dev, setDev] = useState('')
  const join = new URLSearchParams(location.search).get('join')
  return (
    <div className="mx-auto max-w-md pt-10">
      <Hero title="점심 뭐 먹지" sub={join ? '초대받은 팀에 들어가려면 먼저 로그인해 주세요.' : '팀원마다 AI 대리인이 협상해서 오늘 점심을 정해요.'} />
      {/* 카카오 로그인 버튼 디자인 가이드: 노란 배경(#FEE500), 검은 말풍선 심볼, 85% 검은 글자 */}
      <a href={api.loginUrl()} className="mt-8 flex w-full items-center justify-center gap-2 rounded-xl bg-[#FEE500] py-3.5 text-lg font-semibold text-black/85 hover:brightness-95">
        <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden><path fill="#000" d="M12 3C6.48 3 2 6.48 2 10.77c0 2.77 1.86 5.2 4.66 6.57-.2.75-.74 2.72-.85 3.14-.13.52.19.51.4.37.17-.11 2.64-1.79 3.71-2.52.68.1 1.37.15 2.08.15 5.52 0 10-3.48 10-7.71S17.52 3 12 3z" /></svg>
        카카오로 시작하기</a>
      {meta.dev_login && (
        <form className="mt-8 rounded-2xl bg-fill p-4" onSubmit={async (e) => {
          e.preventDefault()
          try { await api.devLogin(dev.trim()); onDone() } catch (err) { toast((err as ApiError).message) }
        }}>
          <label className="text-sm font-bold" htmlFor="dev">개발용 로그인 (AUTH_DEV)</label>
          <div className="mt-2 flex gap-2">
            <input id="dev" value={dev} onChange={(e) => setDev(e.target.value)} placeholder="아무 아이디" className="flex-1 rounded-lg bg-white px-3 py-2" />
            <Button disabled={!dev.trim()}>들어가기</Button>
          </div>
        </form>)}
    </div>
  )
}

// ---------- 팀 만들기·들어가기 ----------
export function Onboarding({ nickname, onDone }: { nickname: string; onDone: (fresh: boolean) => void }) {
  const code = new URLSearchParams(location.search).get('join')
  return code ? <Join code={code} nickname={nickname} onDone={onDone} /> : <CreateTeam nickname={nickname} onDone={onDone} />
}

function clearJoin() {
  const url = new URL(location.href)
  url.searchParams.delete('join')
  history.replaceState(null, '', url)
}

function Join({ code, nickname, onDone }: { code: string; nickname: string; onDone: (fresh: boolean) => void }) {
  const toast = useToast()
  const [info, setInfo] = useState<{ team: Team; unclaimed: User[] } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [name, setName] = useState(nickname)
  useEffect(() => { api.invite(code).then(setInfo).catch((e) => setError(e.message)) }, [code])
  const go = async (body: Parameters<typeof api.join>[1]) => {
    try { await api.join(code, body); clearJoin(); onDone(!body.claim) } catch (e) { toast((e as ApiError).message) }
  }
  if (error) return <div className="mx-auto max-w-md pt-10"><Hero title="초대 링크를 열 수 없어요" sub={error} />
    <Button className="mt-6 w-full" kind="soft" onClick={() => { clearJoin(); location.reload() }}>새 팀 만들기로</Button></div>
  if (!info) return <p className="py-24 text-center text-muted">초대 정보를 불러오는 중…</p>
  return (
    <div className="mx-auto max-w-md pt-10">
      <Hero title={`${info.team.name}에 들어가기`} sub={[info.team.company, info.team.address].filter(Boolean).join(' · ')} />
      {info.unclaimed.length > 0 && (
        <div className="card mt-8 p-5">
          <p className="font-bold">이미 팀에 내 프로필이 있나요?</p>
          <p className="text-sm text-muted">고르면 이 카카오 계정과 연결돼요. 한 번 연결하면 다른 계정이 쓸 수 없어요.</p>
          <div className="mt-3 flex flex-wrap gap-2">{info.unclaimed.map((u) => (
            <Button key={u.id} kind="soft" onClick={() => go({ claim: u.id })}>{u.name}</Button>))}</div>
        </div>)}
      <form className="card mt-4 p-5" onSubmit={(e) => { e.preventDefault(); if (name.trim()) go({ profile: starter(name.trim()) }) }}>
        <label className="font-bold" htmlFor="jname">{info.unclaimed.length ? '새로 들어왔어요' : '팀에서 쓸 이름'}</label>
        <input id="jname" value={name} onChange={(e) => setName(e.target.value)} className={input} />
        <Button className="mt-4 w-full py-3" disabled={!name.trim()}>이 팀으로 시작하기</Button>
      </form>
    </div>
  )
}

function CreateTeam({ nickname, onDone }: { nickname: string; onDone: (fresh: boolean) => void }) {
  const toast = useToast()
  const [f, setF] = useState({ team: '', company: '', address: '', me: nickname })
  const [busy, setBusy] = useState<string | null>(null)
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value })
  const ready = f.team.trim() && f.company.trim() && f.address.trim() && f.me.trim()
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!ready) return
    setBusy('회사 위치를 찾는 중…')
    try {
      const r = await api.createTeam({ name: f.team.trim(), company: f.company.trim(), address: f.address.trim(), profile: starter(f.me.trim()) })
      setBusy('근처 식당을 가져오는 중… (수십 초)')
      for (;;) { // 식당 가져오기는 워커가 한다. 실패해도 팀은 만들어졌으니 들어가고, 식당은 주간 동기화가 채운다
        await new Promise((ok) => setTimeout(ok, 1500))
        const j = await api.job(r.job_id)
        if (j.status === 'finished') { toast(j.message ?? '근처 식당을 가져왔어요.'); break }
        if (j.status === 'failed') { toast(`근처 식당을 가져오지 못했어요: ${j.message ?? ''}`); break }
      }
      onDone(true)
    } catch (err) { setBusy(null); toast((err as ApiError).message) }
  }
  return (
    <div className="mx-auto max-w-md pt-10">
      <Hero title="새 팀 만들기" sub="회사 주소로 근처 식당을 찾아 팀 목록을 만들어요." />
      <form className="card mt-8 p-6" onSubmit={submit}>
        <label className="font-bold" htmlFor="tname">팀 이름</label>
        <input id="tname" value={f.team} onChange={set('team')} placeholder="예: 플랫폼개발팀" className={input} />
        <label className="mt-4 block font-bold" htmlFor="tcompany">회사 이름</label>
        <input id="tcompany" value={f.company} onChange={set('company')} className={input} />
        <label className="mt-4 block font-bold" htmlFor="taddress">회사 주소</label>
        <input id="taddress" value={f.address} onChange={set('address')} placeholder="도로명 주소나 건물 이름" className={input} />
        <label className="mt-4 block font-bold" htmlFor="tme">팀에서 쓸 내 이름</label>
        <input id="tme" value={f.me} onChange={set('me')} className={input} />
        <Button className="mt-6 w-full py-3" disabled={!ready || !!busy}>{busy ?? '팀 만들기'}</Button>
      </form>
      <p className="mt-4 text-center text-sm text-muted">이미 있는 팀에 들어가려면 팀원에게 받은 초대 링크로 들어와 주세요.</p>
    </div>
  )
}
