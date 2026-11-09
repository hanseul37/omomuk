import { createContext, useCallback, useContext, useState, type ReactNode } from 'react'
import { SEAL_COLOR, SEALS } from './lib'
import type { Action } from './api'

export function Seal({ action, size = 'md', fresh = false }: { action: Action | 'agreed'; size?: 'sm' | 'md' | 'lg'; fresh?: boolean }) {
  const [text, tone] = action === 'agreed' ? ['합의', 'yes' as const] : SEALS[action]
  const dim = { sm: 'size-9 text-[.7rem]', md: 'size-10 text-[.8rem]', lg: 'size-14 text-base' }[size]
  return <span role="img" aria-label={text} className={`seal ${dim} ${SEAL_COLOR[tone]} ${fresh ? 'stamp-in' : ''}`}>{text}</span>
}

export function Chip({ on, children, onClick }: { on: boolean; children: ReactNode; onClick: () => void }) {
  return (
    <button type="button" aria-pressed={on} onClick={onClick}
      className={`rounded-full border px-3.5 py-1.5 text-[.92rem] transition-colors ${on
        ? 'border-brand bg-brand text-white' : 'border-line bg-sheet text-ink hover:border-brand/60'}`}>
      {children}
    </button>
  )
}

export function Button({ kind = 'primary', className = '', ...p }:
  React.ButtonHTMLAttributes<HTMLButtonElement> & { kind?: 'primary' | 'soft' | 'text' }) {
  const look = {
    primary: 'bg-brand text-white hover:brightness-95 disabled:bg-line disabled:text-muted',
    soft: 'bg-sheet border border-line text-ink hover:border-brand/60 disabled:text-muted',
    text: 'text-mine underline-offset-4 hover:underline disabled:text-muted',
  }[kind]
  return <button {...p} className={`rounded-xl px-4 py-2.5 font-semibold transition disabled:cursor-not-allowed ${look} ${className}`} />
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
      <div className="mb-2 flex items-baseline justify-between">
        <h2 className="text-lg font-extrabold tracking-tight">{title}</h2>{aside}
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
      <div aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-24 z-50 flex justify-center px-4">
        {msg && <div className="pop-in rounded-full bg-ink px-5 py-2.5 text-sm font-medium text-white shadow-lg">{msg}</div>}
      </div>
    </ToastCtx.Provider>
  )
}
