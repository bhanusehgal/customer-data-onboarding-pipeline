import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api } from '../api'
import type { ExceptionItem, Fix } from '../types'
import { StatusChip, useToast } from '../components/ui'

function fixText(f: Fix | null) {
  if (!f) return null
  switch (f.action) {
    case 'set': return <>set <code>{f.field}</code> = <code>{String(f.value)}</code></>
    case 'swap': return <>swap <code>{f.fields?.[0]}</code> and <code>{f.fields?.[1]}</code></>
    case 'link_customer': return <>link to customer <code>{f.customer_id}</code></>
    case 'drop_record': return <>drop this duplicate</>
    default: return null
  }
}

export default function ExceptionsPage() {
  const [params, setParams] = useSearchParams()
  const qc = useQueryClient()
  const toast = useToast()
  const filters = {
    run_id: params.get('run_id') ?? undefined,
    source: params.get('source') ?? undefined,
    rule_id: params.get('rule_id') ?? undefined,
    status: params.get('status') ?? 'open',
    severity: params.get('severity') ?? undefined,
    limit: '500',
  }
  const list = useQuery({ queryKey: ['exceptions', filters], queryFn: () => api.exceptions(filters) })
  const summary = useQuery({ queryKey: ['exceptions', 'summary-all'], queryFn: () => api.exceptions({ status: 'open', limit: '2000' }) })
  const sources = useQuery({ queryKey: ['sources'], queryFn: api.sources })
  const set = (k: string, v: string) => { const p = new URLSearchParams(params); if (v) p.set(k, v); else p.delete(k); setParams(p) }
  const done = () => qc.invalidateQueries()

  const reprocess = useMutation({
    mutationFn: () => api.reprocess({ run_id: filters.run_id, source: filters.source }),
    onSuccess: (r) => { done(); toast(`Reprocessed ${r.reprocessed}: ${r.loaded} loaded, ${r.still_quarantined} still quarantined`) },
    onError: (e: Error) => toast(e.message, true),
  })
  const bulk = useMutation({
    mutationFn: (rule: string) => api.bulkApply(rule, filters.run_id),
    onSuccess: (r) => { done(); toast(`Applied ${r.applied} fixes (${r.skipped} need a manual decision). Reprocess to re-validate.`) },
  })

  const rules = Object.entries((summary.data?.items ?? []).reduce<Record<string, { n: number; fixable: number }>>((acc, e) => {
    acc[e.rule_id] ??= { n: 0, fixable: 0 }
    acc[e.rule_id].n++
    if (e.fix_available) acc[e.rule_id].fixable++
    return acc
  }, {})).sort((a, b) => b[1].n - a[1].n)

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Exception queue</h1>
          <div className="sub">Records that failed a deterministic check, with the reason and, where one is safe, a suggested fix.
            Fixes only patch the staged record; nothing loads until it passes validation on reprocess.</div>
        </div>
        <button className="btn primary" disabled={reprocess.isPending} onClick={() => reprocess.mutate()}>Reprocess quarantined</button>
      </div>
      <div className="grid cols-2">
        <div className="panel flush">
          <table>
            <thead><tr><th>Open by rule</th><th className="num">Records</th><th className="num">With fix</th><th></th></tr></thead>
            <tbody>
              {rules.map(([rule, c]) => (
                <tr key={rule}>
                  <td><a href="#" onClick={(e) => { e.preventDefault(); set('rule_id', rule) }}><code>{rule}</code></a></td>
                  <td className="num">{c.n}</td><td className="num">{c.fixable}</td>
                  <td>{c.fixable > 0 && <button className="btn small" onClick={() => bulk.mutate(rule)}>apply {c.fixable} fixes</button>}</td>
                </tr>
              ))}
              {rules.length === 0 && <tr><td colSpan={4} className="empty">Queue is empty.</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="panel">
          <h3>Filters</h3>
          <div className="btn-row">
            <select value={filters.source ?? ''} onChange={(e) => set('source', e.target.value)}>
              <option value="">all sources</option>
              {sources.data?.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
            </select>
            <select value={filters.status} onChange={(e) => set('status', e.target.value)}>
              {['open', 'fixed', 'ignored', 'superseded'].map((s) => <option key={s}>{s}</option>)}
            </select>
            <select value={filters.severity ?? ''} onChange={(e) => set('severity', e.target.value)}>
              <option value="">errors + warnings</option><option value="error">errors</option><option value="warn">warnings</option>
            </select>
            {(filters.rule_id || filters.run_id) && <button className="btn" onClick={() => setParams(new URLSearchParams({ status: filters.status }))}>clear {filters.rule_id ?? 'run'} filter</button>}
          </div>
          <p className="small muted" style={{ marginTop: 10 }}>
            Orphan references often clear by themselves: when a customer is fixed and reprocessed, its invoices and tickets
            resolve on the next reprocess. Customers reprocess first.
          </p>
        </div>
      </div>
      <div className="panel flush">
        <table>
          <thead><tr><th>Source</th><th>Record</th><th>Rule</th><th>Reason</th><th>Suggested fix</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            {list.data?.items.map((e) => <ExceptionRow key={e.id} e={e} onDone={done} />)}
            {list.data?.items.length === 0 && <tr><td colSpan={7} className="empty">Nothing here.</td></tr>}
          </tbody>
        </table>
        {list.data && list.data.total > list.data.items.length && <div className="empty">Showing {list.data.items.length} of {list.data.total}</div>}
      </div>
    </>
  )
}

function ExceptionRow({ e, onDone }: { e: ExceptionItem; onDone: () => void }) {
  const toast = useToast()
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState('')
  const [show, setShow] = useState(false)
  const detail = useQuery({ queryKey: ['exception', e.id], queryFn: () => api.exceptionDetail(e.id), enabled: show })
  const act = useMutation({
    mutationFn: (fn: () => Promise<unknown>) => fn(),
    onSuccess: () => { onDone(); setEditing(false) },
    onError: (err: Error) => toast(err.message, true),
  })
  const open = e.status === 'open'
  return (
    <tr>
      <td>{e.source}</td>
      <td><code>{e.record_ref}</code><div><a href="#" className="small" onClick={(ev) => { ev.preventDefault(); setShow(!show) }}>{show ? 'hide' : 'record'}</a></div>
        {show && detail.data && <pre className="json">{JSON.stringify({ row: detail.data.record.row_number, raw: detail.data.record.raw }, null, 1)}</pre>}
      </td>
      <td><code className="small">{e.rule_id}</code>{e.severity === 'warn' && <div><span className="chip warn">warning</span></div>}{e.field && <div className="small muted">{e.field}</div>}</td>
      <td className="small" style={{ maxWidth: 340 }}>{e.reason}</td>
      <td className="small" style={{ maxWidth: 300 }}>
        {fixText(e.suggested_fix)}
        {e.suggested_fix?.confidence && <span className="muted"> ({e.suggested_fix.confidence})</span>}
        {e.suggested_fix?.note && <div className="muted">{e.suggested_fix.note}</div>}
      </td>
      <td><StatusChip status={e.status} /></td>
      <td>
        {open && (
          <div className="btn-row">
            {e.fix_available && <button className="btn small primary" onClick={() => act.mutate(() => api.applyFix(e.id))}>apply fix</button>}
            {e.field && e.severity === 'error' && <button className="btn small" onClick={() => setEditing(!editing)}>edit</button>}
            <button className="btn small" onClick={() => act.mutate(() => api.ignoreException(e.id))}>{e.severity === 'warn' ? 'acknowledge' : 'ignore record'}</button>
          </div>
        )}
        {editing && (
          <div className="btn-row" style={{ marginTop: 6 }}>
            <input placeholder={`new ${e.field}`} value={value} onChange={(ev) => setValue(ev.target.value)} />
            <button className="btn small primary" disabled={!value} onClick={() => act.mutate(() => api.editException(e.id, e.field!, value))}>save</button>
          </div>
        )}
      </td>
    </tr>
  )
}
