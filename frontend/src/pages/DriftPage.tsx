import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../api'
import DriftReportView from '../components/DriftReportView'
import { ago } from '../components/ui'

export default function DriftPage() {
  const sources = useQuery({ queryKey: ['sources'], queryFn: api.sources })
  const [source, setSource] = useState('crm')
  const drift = useQuery({ queryKey: ['drift', source], queryFn: () => api.drift(source), retry: false })
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Schema drift</h1>
          <div className="sub">Every delivery's schema fingerprint (columns, inferred types, null bands) is compared with the one the approved mapping was built on.</div>
        </div>
        <select value={source} onChange={(e) => setSource(e.target.value)}>
          {sources.data?.map((s) => <option key={s.name} value={s.name}>{s.display_name}</option>)}
        </select>
      </div>
      {drift.isError && <div className="panel empty">No runs for this source yet.</div>}
      {drift.data?.latest && (
        <>
          <p className="small">Latest delivery: <Link to={`/runs/${drift.data.latest_run_id}`}>run {drift.data.latest_run_id.slice(0, 8)}</Link></p>
          {drift.data.latest.blocking && <div className="banner bad"><strong>Blocking</strong>Required fields lost their source column. Runs on the current mapping are refused until a new version is approved.</div>}
          <DriftReportView drift={drift.data.latest} />
        </>
      )}
      {drift.data && (
        <div className="panel flush">
          <div className="panel-head" style={{ padding: '14px 16px 0' }}><h2>History</h2></div>
          <table>
            <thead><tr><th>Run</th><th>Schema</th><th>Drift</th><th>When</th></tr></thead>
            <tbody>
              {drift.data.history.map((h) => (
                <tr key={h.run_id}>
                  <td><Link to={`/runs/${h.run_id}`}>{h.run_id.slice(0, 8)}</Link></td>
                  <td><code>{h.fingerprint_hash}</code></td>
                  <td>{h.drift_detected ? <span className={`chip ${h.blocking ? 'bad' : 'warn'}`}>{h.summary}</span> : <span className="muted">{h.summary}</span>}</td>
                  <td className="muted">{ago(h.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}
