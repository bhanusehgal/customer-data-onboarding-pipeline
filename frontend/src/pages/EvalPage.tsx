import { useQuery } from '@tanstack/react-query'
import { api } from '../api'
import { pct } from '../components/ui'

export default function EvalPage() {
  const report = useQuery({ queryKey: ['eval'], queryFn: api.evalLatest, retry: false })
  if (report.isError) return <div className="panel empty">No evaluation report yet. Run <code>python eval/run_eval.py</code>.</div>
  if (!report.data) return <div className="empty">Loading...</div>
  const r = report.data
  const types = Array.from(new Set(r.scenarios.flatMap((s) => Object.keys(s.validation.by_type)))).sort()
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Evaluation</h1>
          <div className="sub">Intentionally messy scenarios run end to end with a simulated reviewer. Generated {new Date(r.generated_at).toLocaleString()} - modes: {r.modes.join(', ')}.</div>
        </div>
      </div>
      <div className="panel flush" style={{ overflowX: 'auto' }}>
        <table>
          <thead>
            <tr><th>Scenario</th><th>Mode</th><th className="num">Mapping accuracy</th><th className="num">Flagged</th><th className="num">Silent errors</th>
              <th className="num">Validation coverage</th><th className="num">After reprocess</th><th className="num">Correction rate</th>
              <th className="num">Decisions</th><th className="num">Est. reviewer min</th></tr>
          </thead>
          <tbody>
            {r.scenarios.map((s) => (
              <tr key={s.scenario + s.mode}>
                <td title={s.description}><b>{s.scenario}</b></td><td>{s.mode}</td>
                <td className="num">{pct(s.mapping.total.accuracy, 1)} <span className="muted">({s.mapping.total.correct}/{s.mapping.total.columns})</span></td>
                <td className="num">{s.mapping.total.flagged}</td>
                <td className="num" style={{ color: s.mapping.total.silent_errors ? 'var(--bad)' : undefined }}>{s.mapping.total.silent_errors}</td>
                <td className="num">{pct(s.validation.coverage, 1)}</td>
                <td className="num">{pct(s.validation.after_reprocess?.coverage, 1)}</td>
                <td className="num">{pct(s.correction.correction_rate, 1)}</td>
                <td className="num">{s.onboarding.mapping_decisions}</td>
                <td className="num">{s.onboarding.est_reviewer_minutes}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="grid cols-2">
        <div className="panel">
          <h2>Drift detection</h2>
          {r.drift.map((d) => (
            <div key={d.mode} className="small" style={{ marginBottom: 8 }}>
              <b>{d.mode}</b>: {pct(d.detection_score)} of checks correct - re-map accuracy {pct(d.remap.accuracy)} - {d.recovery.decisions} decisions
              <div>{Object.entries(d.checks).map(([k, ok]) => <span key={k} className={`chip ${ok ? 'ok' : 'bad'}`} style={{ marginRight: 4 }}>{k}</span>)}</div>
            </div>
          ))}
        </div>
        <div className="panel">
          <h2>Mapping mistakes</h2>
          {r.scenarios.flatMap((s) => Object.entries(s.mapping.by_source).flatMap(([src, m]) => m.details.filter((d) => !d.correct).map((d) => (
            <div key={s.scenario + s.mode + src + d.column} className="small">
              {s.scenario}/{s.mode} {src}: <code>{d.column}</code> &rarr; {d.proposed ?? 'unmapped'} (truth {d.truth ?? 'unmapped'}) <span className={`chip ${d.flagged ? 'warn' : 'bad'}`}>{d.flagged ? 'flagged' : 'silent'}</span>
            </div>
          ))))}
        </div>
      </div>
      <div className="panel flush" style={{ overflowX: 'auto' }}>
        <div className="panel-head" style={{ padding: '14px 16px 0' }}><h2>Validation coverage by defect type</h2></div>
        <table>
          <thead><tr><th>Scenario</th>{types.map((t) => <th key={t} className="num">{t.replaceAll('_', ' ')}</th>)}</tr></thead>
          <tbody>
            {r.scenarios.map((s) => (
              <tr key={s.scenario + s.mode}>
                <td>{s.scenario} <span className="muted">{s.mode}</span></td>
                {types.map((t) => { const c = s.validation.by_type[t]; return <td key={t} className="num" style={{ color: c && c.exact < c.total ? 'var(--warn)' : undefined }}>{c ? `${c.exact}/${c.total}` : '-'}</td> })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
