import { createContext, useCallback, useContext, useState, type ReactNode } from 'react'

export function StatusChip({ status }: { status: string }) {
  const tone: Record<string, string> = {
    completed: 'ok', approved: 'ok', loaded: 'ok', fixed: 'ok', accepted: 'ok',
    draft: 'accent', proposed: 'accent', profiled: 'accent', executing: 'accent', edited: 'accent',
    blocked_drift: 'bad', failed: 'bad', quarantined: 'bad', error: 'bad', open: 'warn', rejected: 'bad',
    warn: 'warn', superseded: '', ignored: '',
  }
  return <span className={`chip ${tone[status] ?? ''}`}>{status.replace('_', ' ')}</span>
}

export function Confidence({ value, flagged }: { value: number; flagged?: boolean }) {
  const pct = Math.round(value * 100)
  const color = flagged ? 'var(--warn)' : value >= 0.85 ? 'var(--ok)' : value >= 0.75 ? '#5c940d' : 'var(--warn)'
  return (
    <span className="conf" title={`confidence ${pct}%`}>
      <span className="bar"><span style={{ width: `${pct}%`, background: color }} /></span>
      {pct}%
    </span>
  )
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div className="stat">
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {hint && <div className="hint">{hint}</div>}
    </div>
  )
}

export function pct(v: number | null | undefined, digits = 0) {
  return v == null ? '-' : `${(v * 100).toFixed(digits)}%`
}

export function ago(iso: string) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`
  return new Date(iso).toLocaleDateString()
}

export function transformLabel(t: { name: string; args: Record<string, unknown> } | null) {
  if (!t) return '-'
  const args = Object.entries(t.args || {})
    .filter(([k]) => k !== 'mapping')
    .map(([k, v]) => `${k}=${Array.isArray(v) ? v.join('|') : String(v)}`)
  if (t.args && 'mapping' in t.args) args.push(`${Object.keys(t.args.mapping as object).length} values`)
  return `${t.name}${args.length ? `(${args.join(', ')})` : ''}`
}

type Toast = { msg: string; err?: boolean } | null
const ToastCtx = createContext<(msg: string, err?: boolean) => void>(() => {})

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toast, setToast] = useState<Toast>(null)
  const show = useCallback((msg: string, err?: boolean) => {
    setToast({ msg, err })
    window.setTimeout(() => setToast(null), err ? 6000 : 3000)
  }, [])
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {toast && <div className={`toast ${toast.err ? 'err' : ''}`}>{toast.msg}</div>}
    </ToastCtx.Provider>
  )
}

export const useToast = () => useContext(ToastCtx)
