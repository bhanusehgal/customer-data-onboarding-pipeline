import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../api'
import type { MappingSpec } from '../types'
import { StatusChip, ago, transformLabel } from '../components/ui'

export default function MappingsPage() {
  const specs = useQuery({ queryKey: ['mappings'], queryFn: () => api.mappings() })
  const [selected, setSelected] = useState<MappingSpec | null>(null)
  const bySource = (specs.data ?? []).reduce<Record<string, MappingSpec[]>>((acc, s) => { (acc[s.source] ??= []).push(s); return acc }, {})
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Mapping versions</h1>
          <div className="sub">Every mapping is versioned. Approved versions are immutable and record who approved them; every run records the version it used.</div>
        </div>
      </div>
      <div className="grid cols-2">
        <div>
          {Object.entries(bySource).map(([source, list]) => (
            <div className="panel flush" key={source}>
              <div className="panel-head" style={{ padding: '14px 16px 0' }}><h2>{source}</h2></div>
              <table>
                <thead><tr><th>Version</th><th>Status</th><th>Mapper</th><th>Approved by</th><th>Created</th></tr></thead>
                <tbody>
                  {list.map((s) => (
                    <tr key={s.id} onClick={() => setSelected(s)} style={{ cursor: 'pointer', background: selected?.id === s.id ? 'var(--accent-soft)' : undefined }}>
                      <td>v{s.version}</td><td><StatusChip status={s.status} /></td><td>{s.mapper_mode}</td>
                      <td>{s.approved_by ?? '-'}</td><td className="muted">{ago(s.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
          {specs.data?.length === 0 && <div className="panel empty">No mappings yet.</div>}
        </div>
        <div>
          {selected ? <SpecDetail spec={selected} /> : <div className="panel empty">Select a version to see its fields and diff.</div>}
        </div>
      </div>
    </>
  )
}

function SpecDetail({ spec }: { spec: MappingSpec }) {
  const diff = useQuery({ queryKey: ['diff', spec.id], queryFn: () => api.diff(spec.id), enabled: !!spec.parent_id })
  const active = spec.fields.filter((f) => f.target_field && f.status !== 'rejected')
  return (
    <div className="panel">
      <h2>{spec.source} v{spec.version} <StatusChip status={spec.status} /></h2>
      {spec.created_from_run_id && <p className="small"><Link to={`/runs/${spec.created_from_run_id}`}>proposed from run {spec.created_from_run_id.slice(0, 8)}</Link></p>}
      {spec.notes && <div className="banner info">{spec.notes}</div>}
      <table>
        <thead><tr><th>Source</th><th>Target</th><th>Transform</th></tr></thead>
        <tbody>{active.map((f) => <tr key={f.source_column}><td><code>{f.source_column}</code></td><td><code>{f.target_field}</code></td><td className="small"><code>{transformLabel(f.transform)}</code></td></tr>)}</tbody>
      </table>
      {diff.data && (
        <>
          <h3 style={{ marginTop: 16 }}>Diff vs v{diff.data.from_version}</h3>
          <ul className="small">
            {diff.data.added.map((a) => <li key={a.source_column}><span className="chip ok">added</span> {a.source_column} &rarr; {a.target_field}</li>)}
            {diff.data.removed.map((a) => <li key={a.source_column}><span className="chip bad">removed</span> {a.source_column} &rarr; {a.target_field}</li>)}
            {diff.data.changed.map((c) => <li key={c.source_column}><span className="chip warn">changed</span> {c.source_column}: {c.from.target_field} &rarr; {c.to.target_field}</li>)}
            {!diff.data.added.length && !diff.data.removed.length && !diff.data.changed.length && <li className="muted">no changes</li>}
          </ul>
        </>
      )}
    </div>
  )
}
