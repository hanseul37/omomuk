import { createContext, useCallback, useContext, useState, type ReactNode } from 'react'
import { SEALS } from './lib'
import type { Action } from './api'

const BADGE = { idea: 'bg-[#E8F0FE] text-[#1B64DA]', yes: 'bg-[#E6F6EC] text-[#1A7F45]', no: 'bg-[#FDECEC] text-[#D22E2E]', rule: 'bg-[#FFF4D6] text-[#9A6B00]' }

/** 발언의 행동(제안·찬성·반대…)이나 결과(합의·판정)를 작은 색 배지로. */
export function Seal({ action, size = 'md', fresh = false }: { action: Action | 'agreed'; size?: 'sm' | 'md' | 'lg'; fresh?: boolean }) {
  const [text, tone] = action === 'agreed' ? ['합의', 'yes' as const] : SEALS[action]
  const dim = { sm: 'px-2 py-0.5 text-[.72rem]', md: 'px-2.5 py-0.5 text-sm', lg: 'px-3.5 py-1.5 text-[.95rem]' }[size]
  return <span role="img" aria-label={text} className={`inline-flex shrink-0 items-center rounded-full font-bold ${dim} ${BADGE[tone]} ${fresh ? 'pop-in' : ''}`}>{text}</span>
}

export function Chip({ on, children, onClick }: { on: boolean; children: ReactNode; onClick: () => void }) {
  return (
    <button type="button" aria-pressed={on} onClick={onClick}
      className={`rounded-full px-4 py-2 text-[.95rem] font-medium transition-colors ${on
        ? 'bg-brand text-white shadow-sm' : 'bg-fill text-ink hover:bg-[#E9ECEF]'}`}>
      {children}
    </button>
  )
}

export function Button({ kind = 'primary', className = '', ...p }:
  React.ButtonHTMLAttributes<HTMLButtonElement> & { kind?: 'primary' | 'soft' | 'text' }) {
  const look = {
    primary: 'bg-brand text-white shadow-sm hover:brightness-95 disabled:bg-line disabled:text-muted disabled:shadow-none',
    soft: 'bg-fill text-ink hover:bg-[#E9ECEF] disabled:text-muted',
    text: 'text-mine underline-offset-4 hover:underline disabled:text-muted',
  }[kind]
  return <button {...p} className={`rounded-2xl px-5 py-3 font-bold transition disabled:cursor-not-allowed ${look} ${className}`} />
}

export function Empty({ icon, title, children }: { icon: string; title: string; children: ReactNode }) {
  return (
    <div className="px-4 py-12 text-center text-muted">
      <div className="text-5xl" aria-hidden>{icon}</div>
      <p className="mt-3 text-lg font-bold text-ink">{title}</p>
      <p className="mt-1 leading-relaxed">{children}</p>
    </div>
  )
}

export function Section({ title, children, aside }: { title: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section className="mt-6">
      <div className="mb-3 flex items-baseline justify-between">
        <h2 className="text-[1.05rem] font-bold tracking-tight">{title}</h2>{aside}
      </div>
      {children}
    </section>
  )
}

const ToastCtx = createContext<(msg: string) => void>(() => {})
export const useToast = () => useContext(ToastCtx)

export function ToastHost({ children }: { children: ReactNode }) {
  const [msg, setMsg] = useState<string | null>(null)
  const show = useCallback((m: string) => {
    setMsg(m)
    setTimeout(() => setMsg((cur) => (cur === m ? null : cur)), 2600)
  }, [])
  return (
    <ToastCtx.Provider value={show}>
      {children}
      <div aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-8 z-50 flex justify-center px-4">
        {msg && <div className="pop-in rounded-full bg-ink px-5 py-2.5 text-sm font-medium text-white shadow-lg">{msg}</div>}
      </div>
    </ToastCtx.Provider>
  )
}
