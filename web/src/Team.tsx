import { useEffect, useState } from 'react'
import { api, ApiError, type Team, type User } from './api'
import { Button, Section, useToast } from './ui'

const input = 'mt-2 w-full rounded-xl border-2 border-transparent bg-fill px-4 py-3 outline-none focus:border-brand focus:bg-white'
type Info = Team & { restaurants: number; notify: boolean }

export const inviteLink = (code?: string) => `${location.origin}/?join=${code ?? ''}`

// ---------- 팀 설정: 팀 정보, 초대 링크, 팀원, Teams 알림 (팀원 누구나 고칠 수 있다) ----------
export function TeamSettings({ me, members, onChanged }: { me: string; members: User[]; onChanged: () => void }) {
  const toast = useToast()
  const [t, setT] = useState<Info | null>(null)
  const [f, setF] = useState({ name: '', company: '', address: '' })
  const [busy, setBusy] = useState<string | null>(null)
  const [hook, setHook] = useState('')
  const load = () => api.team().then((x) => { setT(x); setF({ name: x.name, company: x.company, address: x.address }) })
    .catch((e) => toast(e.message))
  useEffect(() => { load() }, []) // eslint-disable-line react-hooks/exhaustive-deps
  if (!t) return <p className="py-24 text-center text-muted">불러오는 중…</p>

  const run = async (label: string, work: () => Promise<void>) => {
    setBusy(label)
    try { await work() } catch (e) { toast((e as ApiError).message) } finally { setBusy(null) }
  }
  const save = () => run('저장하는 중…', async () => {
    const moved = f.address.trim() !== t.address
    if (moved) setBusy('회사 위치를 찾는 중…')
    const r = await api.editTeam({ name: f.name.trim(), company: f.company.trim(), address: f.address.trim() })
    if (r.job_id) {
      setBusy('새 주소 근처 식당을 가져오는 중… (수십 초)')
      const j = await api.waitJob(r.job_id)
      toast(j.status === 'finished' ? j.message ?? '근처 식당을 다시 가져왔어요.' : `식당을 가져오지 못했어요: ${j.message ?? ''}`)
    } else toast('저장했어요.')
    await load(); onChanged()
  })
  const copy = async (text: string) => {
    try { await navigator.clipboard.writeText(text); toast('초대 링크를 복사했어요.') } catch { toast(text) }
  }

  return (
    <div className="grid max-w-3xl gap-4">
      <div className="card p-7">
        <h1 className="text-2xl font-extrabold tracking-tight">팀 설정</h1>
        <p className="mt-1 text-muted">팀원 누구나 고칠 수 있어요.</p>
        <label className="mt-5 block font-bold" htmlFor="sname">팀 이름</label>
        <input id="sname" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} className={input} />
        <label className="mt-4 block font-bold" htmlFor="scompany">회사 이름</label>
        <input id="scompany" value={f.company} onChange={(e) => setF({ ...f, company: e.target.value })} className={input} />
        <label className="mt-4 block font-bold" htmlFor="saddress">회사 주소</label>
        <input id="saddress" value={f.address} onChange={(e) => setF({ ...f, address: e.target.value })} className={input} />
        <p className="mt-2 text-sm text-muted">지금 근처 식당 {t.restaurants}곳. 주소를 바꾸면 새 주소 근처 식당을 다시 가져와요.</p>
        <Button className="mt-5 w-full py-3" disabled={!!busy || !f.name.trim() || !f.company.trim() || (!f.address.trim() && !!t.address)} onClick={save}>
          {busy ?? '저장'}</Button>
      </div>

      <div className="card p-7">
        <Section title="초대 링크" aside={<span className="text-sm text-muted">이 링크로 들어온 사람만 팀에 들어와요</span>}>
          <div className="flex gap-2">
            <input readOnly value={inviteLink(t.invite_code)} aria-label="초대 링크" className="flex-1 rounded-xl bg-fill px-4 py-3 text-sm" />
            <Button kind="soft" onClick={() => copy(inviteLink(t.invite_code))}>복사</Button>
          </div>
          <Button kind="text" className="mt-2 px-0" disabled={!!busy} onClick={() => {
            if (confirm('새 링크를 만들면 지금 링크로는 더 들어올 수 없어요. 만들까요?'))
              run('만드는 중…', async () => { const r = await api.renewInvite(); setT({ ...t, invite_code: r.invite_code }); toast('새 초대 링크를 만들었어요.'); onChanged() })
          }}>새 링크 만들기</Button>
        </Section>
      </div>

      <div className="card p-7">
        <Section title="Teams 알림" aside={<span className="text-sm text-muted">{t.notify ? '켜져 있어요' : '꺼져 있어요'}</span>}>
          <p className="text-sm text-muted">점심이 정해지면 Teams로 알려요. Teams의 Workflows 앱에서 "채팅에 웹후크 알림 보내기" 템플릿으로 만든 주소를 넣어 주세요.</p>
          <input value={hook} onChange={(e) => setHook(e.target.value)} placeholder={t.notify ? '바꾸려면 새 주소를 넣어 주세요' : 'https://…logic.azure.com/…'}
            aria-label="Teams 웹훅 주소" className={input} />
          <div className="mt-3 flex gap-2">
            <Button disabled={!!busy || !hook.trim()} onClick={() => run('저장하는 중…', async () => {
              const r = await api.setNotify(hook.trim()); setHook(''); setT({ ...t, notify: r.notify }); toast('알림 주소를 저장했어요.')
            })}>저장</Button>
            <Button kind="soft" disabled={!!busy || !t.notify} onClick={() => run('보내는 중…', async () => {
              await api.testNotify(); toast('시험 알림을 보냈어요. Teams를 확인해 주세요.')
            })}>시험 보내기</Button>
            <Button kind="text" disabled={!!busy || !t.notify} onClick={() => run('끄는 중…', async () => {
              const r = await api.setNotify(''); setT({ ...t, notify: r.notify }); toast(r.notify ? '등록한 주소를 지웠어요. 서버 설정(.env)의 기본 주소로 계속 알려요.' : '알림을 껐어요.')
            })}>알림 끄기</Button>
          </div>
        </Section>
      </div>

      <div className="card p-7">
        <Section title="팀원" aside={<span className="text-sm text-muted">{members.length}명</span>}>
          <ul className="divide-y divide-line">{members.map((u) => (
            <li key={u.id} className="flex items-center justify-between py-2.5">
              <span className="font-semibold">{u.name}{u.id === me && <span className="ml-1 text-sm text-muted">(나)</span>}</span>
              {u.id !== me && <Button kind="text" disabled={!!busy} onClick={() => {
                if (confirm(`${u.name}님을 팀에서 내보낼까요? 지난 기록은 남고, 다시 들어오려면 초대 링크가 필요해요.`))
                  run('내보내는 중…', async () => { await api.removeMember(u.id); toast(`${u.name}님을 내보냈어요.`); onChanged() })
              }}>내보내기</Button>}
            </li>))}</ul>
        </Section>
        <Button kind="soft" className="mt-6 w-full" disabled={!!busy} onClick={() => {
          if (confirm('팀에서 나갈까요? 지난 기록은 팀에 남고, 이 카카오 계정으로 다른 팀을 만들거나 들어갈 수 있어요.'))
            run('나가는 중…', async () => { await api.leaveTeam(); onChanged() })
        }}>팀 나가기</Button>
      </div>
    </div>
  )
}
