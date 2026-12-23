import type { DriftReport } from '../types'

export default function DriftReportView({ drift }: { drift: DriftReport }) {
  if (!drift.detected) return <div className="banner ok"><strong>No drift</strong>{drift.summary}</div>
  return (
    <div className="panel">
      <h2>What changed {drift.against_version != null && <span className="muted small">vs the schema mapping v{drift.against_version} was built on</span>}</h2>
      <div className="grid cols-4 small" style={{ marginBottom: 12 }}>
        <div><b>Renamed</b>{drift.renamed?.length ? drift.renamed.map((r) => <div key={r.from}><code>{r.from}</code> &rarr; <code>{r.to}</code> <span className="muted">({Math.round(r.score * 100)}%)</span></div>) : <div className="muted">none</div>}</div>
        <div><b>Removed</b>{drift.removed?.length ? drift.removed.map((c) => <div key={c}><code>{c}</code></div>) : <div className="muted">none</div>}</div>
        <div><b>Type changed</b>{drift.type_changed?.length ? drift.type_changed.map((t) => <div key={t.column}><code>{t.column}</code> {t.from} &rarr; {t.to}</div>) : <div className="muted">none</div>}</div>
        <div><b>Added</b>{drift.added?.length ? drift.added.map((c) => <div key={c}><code>{c}</code></div>) : <div className="muted">none</div>}</div>
      </div>
      {drift.impacted_fields && drift.impacted_fields.length > 0 && (
        <table>
          <thead><tr><th>Canonical field</th><th>Was mapped from</th><th>Change</th><th>Impact</th><th>Suggested remap</th></tr></thead>
          <tbody>
            {drift.impacted_fields.map((i) => (
              <tr key={i.target_field}>
                <td><code>{i.target_field}</code> {i.required && <span className="chip bad">required</span>}</td>
                <td><code>{i.source_column}</code></td>
                <td><span className="chip warn">{i.change.replace('_', ' ')}</span></td>
                <td className="small">{i.detail}</td>
                <td>{i.suggestion ? <code>{i.suggestion.source_column}</code> : <span className="muted">needs a decision</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
