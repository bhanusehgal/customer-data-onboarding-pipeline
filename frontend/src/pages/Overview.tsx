import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api'
import type { SourceInfo } from '../types'
import { Stat, StatusChip, ago, pct, useToast } from '../components/ui'

function SourceCard({ s }: { s: SourceInfo }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const toast = useToast()
  const input = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  const ingest = useMutation({
    mutationFn: (file?: File) => (file ? api.upload(s.name, file) : api.pull(s.name)),
    onSuccess: (run) => {
      qc.invalidateQueries()
      toast(run.deduplicated ? 'Same data as an earlier run: opened that run instead' : `Ingested ${run.record_count} records`)
      nav(`/runs/${run.id}`)
    },
    onError: (e: Error) => toast(e.message, true),
  })
  const run = s.latest_run
  const exec = run?.summary.execution
  return (
    <div className="panel">
      <div className="panel-head">
        <div>
          <h2 style={{ marginBottom: 2 }}>{s.display_name}</h2>
          <span className="muted small">{s.connector.toUpperCase()} &rarr; <code>{s.entity}</code></span>
        </div>
        {s.approved_mapping ? <span className="chip ok">mapping v{s.approved_mapping.version}</span> : <span className="chip">no mapping yet</span>}
      </div>
      {s.connector === 'rest' ? (
        <button className="btn primary" disabled={ingest.isPending} onClick={() => ingest.mutate(undefined)}>
          {ingest.isPending ? 'Pulling...' : 'Pull from billing API'}
        </button>
      ) : (
        <label
          className={`drop ${over ? 'over' : ''}`}
          onDragOver={(e) => { e.preventDefault(); setOver(true) }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files[0]; if (f) ingest.mutate(f) }}
        >
          <input ref={input} type="file" accept=".csv,.xlsx,.json,.jsonl,.ndjson" onChange={(e) => { const f = e.target.files?.[0]; if (f) ingest.mutate(f); e.target.value = '' }} />
          {ingest.isPending ? 'Uploading...' : <>Drop a {s.connector.toUpperCase()} export here or <u>browse</u></>}
        </label>
      )}
      {run && (
        <div style={{ marginTop: 12 }} className="small">
          <Link to={`/runs/${run.id}`}>Latest run</Link> <StatusChip status={run.status} /> <span className="muted">{ago(run.created_at)} - {run.record_count} records</span>
          {exec && <div className="muted">loaded {exec.loaded}, quarantined {exec.quarantined} ({pct(exec.exception_rate)})</div>}
          {run.drift?.detected && <div style={{ color: run.drift.blocking ? 'var(--bad)' : 'var(--warn)' }}>Drift: {run.drift.summary}</div>}
        </div>
      )}
    </div>
  )
}

export default function Overview() {
  const sources = useQuery({ queryKey: ['sources'], queryFn: api.sources })
  const stats = useQuery({ queryKey: ['stats'], queryFn: api.stats })
  const runs = useQuery({ queryKey: ['runs'], queryFn: () => api.runs() })
  const alerts = useQuery({ queryKey: ['alerts'], queryFn: api.alerts, refetchInterval: 15000 })
  const open = useQuery({ queryKey: ['exceptions', 'open-total'], queryFn: () => api.exceptions({ status: 'open', severity: 'error', limit: '1' }) })
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Sources &amp; runs</h1>
          <div className="sub">Upload a file or pull from the API. The pipeline profiles it, proposes a mapping for review, then validates and loads.</div>
        </div>
      </div>
      <div className="grid cols-4" style={{ marginBottom: 16 }}>
        <Stat label="Customers" value={stats.data?.customer ?? 0} />
        <Stat label="Invoices" value={stats.data?.invoice ?? 0} />
        <Stat label="Support tickets" value={stats.data?.support_ticket ?? 0} />
        <Stat label="Open exceptions" value={<Link to="/exceptions">{open.data?.total ?? 0}</Link>} hint="records waiting for a decision" />
      </div>
      <div className="grid cols-3">
        {sources.data?.map((s) => <SourceCard key={s.name} s={s} />)}
      </div>
      <div className="grid cols-2">
        <div className="panel flush">
          <div className="panel-head" style={{ padding: '14px 16px 0' }}><h2>Recent runs</h2></div>
          <table>
            <thead><tr><th>Source</th><th>Status</th><th className="num">Records</th><th className="num">Loaded</th><th className="num">Quarantined</th><th>When</th></tr></thead>
            <tbody>
              {runs.data?.slice(0, 10).map((r) => (
                <tr key={r.id}>
                  <td><Link to={`/runs/${r.id}`}>{r.source}</Link> <span className="muted small">{r.filename ?? r.origin}</span></td>
                  <td><StatusChip status={r.status} /></td>
                  <td className="num">{r.record_count}</td>
                  <td className="num">{r.summary.execution?.loaded ?? '-'}</td>
                  <td className="num">{r.summary.execution?.quarantined ?? '-'}</td>
                  <td className="muted">{ago(r.created_at)}</td>
                </tr>
              ))}
              {runs.data?.length === 0 && <tr><td colSpan={6} className="empty">No runs yet: start with the CRM export (customers load first).</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="panel flush">
          <div className="panel-head" style={{ padding: '14px 16px 0' }}><h2>Alerts</h2></div>
          <table>
            <tbody>
              {alerts.data?.slice(0, 10).map((a) => (
                <tr key={a.id}>
                  <td style={{ width: 90 }}><span className={`chip ${a.severity === 'critical' ? 'bad' : a.severity === 'warning' ? 'warn' : ''}`}>{a.severity}</span></td>
                  <td><code>{a.kind}</code><div className="small">{a.message}</div></td>
                  <td className="muted small" style={{ whiteSpace: 'nowrap' }}>{ago(a.created_at)}</td>
                </tr>
              ))}
              {alerts.data?.length === 0 && <tr><td className="empty">No alerts.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}
