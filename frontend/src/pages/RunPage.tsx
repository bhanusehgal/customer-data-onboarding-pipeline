import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import { ApiError, api } from '../api'
import type { ColumnProfile, FieldDef, MappingField, MappingSpec, Run } from '../types'
import { Confidence, Stat, StatusChip, ago, pct, transformLabel, useToast } from '../components/ui'
import DriftReportView from '../components/DriftReportView'

type Tab = 'profile' | 'mapping' | 'results'

export default function RunPage() {
  const { id = '' } = useParams()
  const run = useQuery({ queryKey: ['run', id], queryFn: () => api.run(id) })
  const [tab, setTab] = useState<Tab | null>(null)
  if (run.isLoading) return <div className="empty">Loading...</div>
  if (!run.data) return <div className="empty">Run not found.</div>
  const r = run.data
  const current: Tab = tab ?? (r.status === 'completed' ? 'results' : r.status === 'profiled' ? 'profile' : 'mapping')
  return (
    <>
      <div className="page-head">
        <div>
          <h1>{r.source} run <StatusChip status={r.status} /></h1>
          <div className="sub">
            {r.filename ?? 'API pull'} - {r.record_count} records - <code>{r.entity}</code> - schema <code>{r.fingerprint_hash}</code> - {ago(r.created_at)}
            {r.summary.connector && <> - {r.summary.connector.pages} pages, {r.summary.connector.retries} retries</>}
          </div>
        </div>
        <Link to="/" className="btn">Back</Link>
      </div>
      {r.drift?.detected && (
        <div className={`banner ${r.drift.blocking ? 'bad' : 'warn'}`}>
          <strong>Schema drift vs mapping v{r.drift.against_version}: {r.drift.summary}</strong>
          {r.drift.blocking
            ? 'Required fields of the approved mapping are affected, so this delivery cannot run on it. Propose a new mapping version below.'
            : 'The approved mapping still covers every required field; affected optional fields are listed in the drift report.'}{' '}
          <Link to="/drift">Open drift report</Link>
        </div>
      )}
      {r.error && <div className="banner bad"><strong>Run failed</strong>{r.error}</div>}
      <div className="tabs">
        {(['profile', 'mapping', 'results'] as Tab[]).map((t) => (
          <button key={t} className={current === t ? 'active' : ''} onClick={() => setTab(t)}>
            {{ profile: '1. Profile', mapping: '2. Mapping review', results: '3. Validate & load' }[t]}
          </button>
        ))}
      </div>
      {current === 'profile' && <ProfileTab run={r} />}
      {current === 'mapping' && <MappingTab run={r} onApproved={() => setTab('results')} />}
      {current === 'results' && <ResultsTab run={r} />}
    </>
  )
}

function ProfileTab({ run }: { run: Run }) {
  const profile = useQuery({ queryKey: ['profile', run.id], queryFn: () => api.profile(run.id) })
  return (
    <>
      {run.drift?.detected && <DriftReportView drift={run.drift} />}
      <div className="panel flush">
        <table>
          <thead><tr><th>Column</th><th>Inferred type</th><th className="num">Null %</th><th className="num">Distinct</th><th>Patterns</th><th>Sample values</th></tr></thead>
          <tbody>
            {profile.data?.columns.map((c) => (
              <tr key={c.name}>
                <td><code>{c.name}</code></td>
                <td><span className="chip">{c.inferred_type}</span></td>
                <td className="num">{pct(c.null_pct, 1)}</td>
                <td className="num">{c.distinct_count}</td>
                <td className="small muted">
                  {c.date_formats[0] && <div>date {c.date_formats[0].format} ({pct(c.date_formats[0].match)})</div>}
                  {Object.entries(c.patterns).filter(([k, v]) => v > 0.5 && k !== 'uniqueness').map(([k, v]) => <div key={k}>{k} {pct(v)}</div>)}
                  {c.numeric && <div>{c.numeric.min} .. {c.numeric.max}</div>}
                </td>
                <td><div className="samples" title={c.samples.join(' | ')}>{c.samples.join(' | ')}</div></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

function MappingTab({ run, onApproved }: { run: Run; onApproved: () => void }) {
  const qc = useQueryClient()
  const toast = useToast()
  const specs = useQuery({ queryKey: ['mappings', run.source], queryFn: () => api.mappings(run.source) })
  const schema = useQuery({ queryKey: ['schema'], queryFn: api.schema })
  const profile = useQuery({ queryKey: ['profile', run.id], queryFn: () => api.profile(run.id) })
  const health = useQuery({ queryKey: ['health'], queryFn: api.health })
  const [mode, setMode] = useState<string>('')
  const [approver, setApprover] = useState('')
  const [problems, setProblems] = useState<string[]>([])

  const forRun = specs.data?.filter((s) => s.created_from_run_id === run.id && s.status !== 'rejected') ?? []
  const spec: MappingSpec | undefined = forRun[0]
  const approved = specs.data?.find((s) => s.status === 'approved')
  const entityFields = schema.data?.entities[run.entity]?.fields ?? {}
  const cols = useMemo(() => Object.fromEntries((profile.data?.columns ?? []).map((c) => [c.name, c])), [profile.data])

  const refresh = () => { qc.invalidateQueries({ queryKey: ['mappings'] }); qc.invalidateQueries({ queryKey: ['run', run.id] }); qc.invalidateQueries({ queryKey: ['sources'] }) }
  const propose = useMutation({
    mutationFn: () => api.propose(run.id, mode || undefined),
    onSuccess: () => { refresh(); toast('Mapping proposed: review the flagged rows') },
    onError: (e: Error) => toast(e.message, true),
  })
  const patch = useMutation({
    mutationFn: (fields: Record<string, unknown>[]) => api.patchMapping(spec!.id, fields),
    onSuccess: refresh,
    onError: (e: Error) => toast(e.message, true),
  })
  const approve = useMutation({
    mutationFn: () => api.approve(spec!.id, approver.trim()),
    onSuccess: (s) => { setProblems([]); refresh(); toast(`Mapping v${s.version} approved`); onApproved() },
    onError: (e: Error) => {
      if (e instanceof ApiError && Array.isArray(e.details)) setProblems(e.details as string[])
      toast(e.message, true)
    },
  })

  const meta = run.summary.proposal
  if (!spec) {
    return (
      <div className="panel">
        <h2>Propose a mapping</h2>
        <p className="muted">
          The mapper reads column names and profiles (never raw rows; samples are masked before they reach the model)
          and proposes a target field and a whitelisted transform for each column, with a confidence and an explanation.
          Nothing runs until a person approves it.
        </p>
        {approved && <p className="small">An approved mapping exists (v{approved.version}). {run.drift?.detected ? 'This delivery drifted from it.' : 'This delivery matches its schema, so you can also run it directly from step 3.'}</p>}
        <div className="btn-row">
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="">mode: server default ({health.data?.mapper_mode ?? '...'})</option>
            <option value="hybrid">hybrid (Claude + rules)</option>
            <option value="llm">llm (Claude only)</option>
            <option value="heuristic">heuristic (rules only, offline)</option>
          </select>
          <button className="btn primary" disabled={propose.isPending} onClick={() => propose.mutate()}>
            {propose.isPending ? 'Proposing... (the model can take ~30 s)' : 'Propose mapping'}
          </button>
        </div>
      </div>
    )
  }

  const editable = spec.status === 'draft'
  const flagged = spec.fields.filter((f) => f.needs_review && !f.reviewed).length
  const requiredMissing = spec.unmapped_targets.filter((t) => t.required)
  return (
    <>
      <div className="panel">
        <div className="panel-head">
          <div>
            <h2 style={{ marginBottom: 2 }}>Mapping v{spec.version} <StatusChip status={spec.status} /></h2>
            <div className="small muted">
              proposed by <b>{spec.mapper_mode}</b> mapper
              {meta?.llm && <> - {meta.llm.model}, {meta.llm.input_tokens + meta.llm.output_tokens} tokens, ~${meta.llm.est_cost_usd.toFixed(3)}{meta.llm.cached ? ' (cached)' : `, ${meta.llm.latency_s}s`}</>}
              {spec.approved_by && <> - approved by {spec.approved_by} {ago(spec.approved_at!)}</>}
            </div>
          </div>
          {editable && (
            <div className="btn-row">
              <button className="btn" disabled={patch.isPending} onClick={() => patch.mutate(spec.fields.filter((f) => !f.needs_review && f.status === 'proposed').map((f) => ({ source_column: f.source_column, status: 'accepted' })))}>
                Accept all confident
              </button>
              <button className="btn danger" onClick={() => api.rejectMapping(spec.id).then(refresh)}>Discard draft</button>
            </div>
          )}
        </div>
        {meta?.fallback_reason && <div className="banner warn"><strong>Model unavailable, so the rule-based mapper was used</strong>{meta.fallback_reason}</div>}
        {spec.notes && <div className="banner info">{spec.notes}</div>}
        {meta?.questions_for_customer && meta.questions_for_customer.length > 0 && (
          <details style={{ marginBottom: 8 }}>
            <summary>Questions worth asking the customer ({meta.questions_for_customer.length})</summary>
            <ul className="small">{meta.questions_for_customer.map((q) => <li key={q}>{q}</li>)}</ul>
          </details>
        )}
        <div className="btn-row small">
          <span className="chip warn">{flagged} flagged for review</span>
          {requiredMissing.length > 0 && <span className="chip bad">unmapped required: {requiredMissing.map((t) => t.field).join(', ')}</span>}
          {spec.unmapped_targets.filter((t) => !t.required).length > 0 && <span className="chip">unmapped optional: {spec.unmapped_targets.filter((t) => !t.required).map((t) => t.field).join(', ')}</span>}
        </div>
      </div>

      <div className="panel flush">
        <table>
          <thead>
            <tr><th>Source column</th><th>Samples</th><th></th><th>Canonical field</th><th>Transform</th><th>Confidence</th><th>Why</th><th>Decision</th></tr>
          </thead>
          <tbody>
            {spec.fields.map((f) => (
              <FieldRow key={f.source_column} f={f} col={cols[f.source_column]} entityFields={entityFields} editable={editable}
                onPatch={(u) => patch.mutate([{ source_column: f.source_column, ...u }])} />
            ))}
          </tbody>
        </table>
      </div>

      {editable && (
        <div className="panel">
          <h2>Approve</h2>
          <p className="muted small">Approval freezes this version. Later changes create v{spec.version + 1}, with a diff against this one.</p>
          {problems.length > 0 && <div className="banner warn"><strong>Not ready yet</strong><ul style={{ margin: 0 }}>{problems.map((p) => <li key={p}>{p}</li>)}</ul></div>}
          <div className="btn-row">
            <input placeholder="your name" value={approver} onChange={(e) => setApprover(e.target.value)} />
            <button className="btn primary" disabled={!approver.trim() || approve.isPending} onClick={() => approve.mutate()}>Approve mapping v{spec.version}</button>
          </div>
        </div>
      )}
      {spec.parent_id && <DiffPanel spec={spec} />}
    </>
  )
}

function FieldRow({ f, col, entityFields, editable, onPatch }: {
  f: MappingField; col?: ColumnProfile; entityFields: Record<string, FieldDef>; editable: boolean
  onPatch: (u: Record<string, unknown>) => void
}) {
  const [editing, setEditing] = useState(false)
  const [json, setJson] = useState(JSON.stringify(f.transform ?? { name: 'trim', args: {} }, null, 1))
  const [err, setErr] = useState('')
  const decided = f.status === 'accepted' || f.status === 'edited'
  return (
    <tr className={f.status === 'rejected' ? 'rejected' : f.needs_review && !f.reviewed ? 'flag' : ''}>
      <td><code>{f.source_column}</code>{col && <div className="small muted">{col.inferred_type}, {pct(col.null_pct)} null</div>}</td>
      <td><div className="samples" style={{ maxWidth: 170 }} title={col?.samples.join(' | ')}>{col?.samples.slice(0, 3).join(' | ')}</div></td>
      <td className="arrow">&rarr;</td>
      <td>
        {editable ? (
          <select value={f.target_field ?? ''} onChange={(e) => onPatch({ target_field: e.target.value || null, status: 'accepted' })}>
            <option value="">(not mapped)</option>
            {Object.values(entityFields).map((fd) => <option key={fd.name} value={fd.name}>{fd.name}{fd.required ? ' *' : ''}</option>)}
          </select>
        ) : <code>{f.target_field ?? '-'}</code>}
        {f.alternatives.length > 0 && <div className="small muted">alt: {f.alternatives.map((a) => a.target_field).join(', ')}</div>}
      </td>
      <td>
        <code className="small">{transformLabel(f.transform)}</code>
        {editable && f.target_field && !editing && <div><button className="btn small" onClick={() => setEditing(true)}>edit</button></div>}
        {editing && (
          <div style={{ minWidth: 240 }}>
            <textarea rows={4} value={json} onChange={(e) => setJson(e.target.value)} />
            <div className="btn-row">
              <button className="btn small primary" onClick={() => {
                try { onPatch({ transform: JSON.parse(json), status: 'accepted' }); setEditing(false); setErr('') } catch { setErr('invalid JSON') }
              }}>save</button>
              <button className="btn small" onClick={() => setEditing(false)}>cancel</button>
            </div>
            {err && <div className="error-text">{err}</div>}
          </div>
        )}
      </td>
      <td><Confidence value={f.confidence} flagged={f.needs_review} />{f.needs_review && !f.reviewed && <div><span className="chip warn">review</span></div>}</td>
      <td>
        <div className="rationale">{f.rationale}</div>
        {f.notes.length > 0 && <ul className="notes">{f.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
        <div className="small muted">{f.proposer}</div>
      </td>
      <td>
        {editable ? (
          <div className="btn-row">
            <button className={`btn small ${decided ? 'primary' : ''}`} onClick={() => onPatch({ status: 'accepted' })}>{decided ? 'accepted' : 'accept'}</button>
            <button className={`btn small ${f.status === 'rejected' ? 'danger' : ''}`} onClick={() => onPatch({ status: 'rejected' })}>reject</button>
          </div>
        ) : <StatusChip status={f.status} />}
      </td>
    </tr>
  )
}

function DiffPanel({ spec }: { spec: MappingSpec }) {
  const diff = useQuery({ queryKey: ['diff', spec.id, spec.fields], queryFn: () => api.diff(spec.id) })
  if (!diff.data) return null
  const d = diff.data
  const none = !d.added.length && !d.removed.length && !d.changed.length
  return (
    <div className="panel">
      <h2>Changes vs v{d.from_version}</h2>
      {none && <p className="muted">No mapping changes.</p>}
      <ul className="small">
        {d.added.map((a) => <li key={`a${a.source_column}`}><span className="chip ok">added</span> <code>{a.source_column}</code> &rarr; {a.target_field}</li>)}
        {d.removed.map((a) => <li key={`r${a.source_column}`}><span className="chip bad">removed</span> <code>{a.source_column}</code> &rarr; {a.target_field}</li>)}
        {d.changed.map((c) => (
          <li key={`c${c.source_column}`}><span className="chip warn">changed</span> <code>{c.source_column}</code>: {c.from.target_field} {transformLabel(c.from.transform as MappingField['transform'])} &rarr; {c.to.target_field} {transformLabel(c.to.transform as MappingField['transform'])}</li>
        ))}
      </ul>
    </div>
  )
}

function ResultsTab({ run }: { run: Run }) {
  const qc = useQueryClient()
  const toast = useToast()
  const specs = useQuery({ queryKey: ['mappings', run.source], queryFn: () => api.mappings(run.source) })
  const approved = specs.data?.find((s) => s.status === 'approved')
  const [blocked, setBlocked] = useState<string | null>(null)
  const execute = useMutation({
    mutationFn: () => api.execute(run.id),
    onSuccess: () => { qc.invalidateQueries(); toast('Validation complete') },
    onError: (e: Error) => { setBlocked(e.message); qc.invalidateQueries({ queryKey: ['run', run.id] }); toast(e.message, true) },
  })
  const reprocess = useMutation({
    mutationFn: () => api.reprocess({ run_id: run.id }),
    onSuccess: (r) => { qc.invalidateQueries(); toast(`Reprocessed ${r.reprocessed}: ${r.loaded} loaded, ${r.still_quarantined} still quarantined`) },
  })
  const ex = run.summary.execution
  return (
    <>
      {!ex && (
        <div className="panel">
          <h2>Validate &amp; load</h2>
          {approved ? (
            <>
              <p className="muted">Runs deterministic checks with mapping v{approved.version}: transforms, types, required fields,
                customer identity and references, duplicates, and business rules. Valid records are upserted; the rest go to the exception queue.</p>
              <button className="btn primary" disabled={execute.isPending} onClick={() => execute.mutate()}>{execute.isPending ? 'Running...' : `Run with mapping v${approved.version}`}</button>
              {blocked && <div className="error-text">{blocked}</div>}
            </>
          ) : <p className="muted">Approve a mapping first (step 2).</p>}
        </div>
      )}
      {ex && (
        <>
          <div className="grid cols-4" style={{ marginBottom: 16 }}>
            <Stat label="Records" value={ex.records} hint={`mapping v${ex.mapping_version ?? '?'}`} />
            <Stat label="Loaded" value={ex.loaded} hint={`${ex.inserted ?? 0} new, ${ex.updated ?? 0} updated, ${ex.unchanged ?? 0} unchanged`} />
            <Stat label="Quarantined" value={ex.quarantined} hint={`${pct(ex.exception_rate, 1)} exception rate`} />
            <Stat label="Ignored" value={ex.ignored} hint="excluded by a reviewer" />
          </div>
          <div className="panel">
            <div className="panel-head">
              <h2>Open exceptions by rule</h2>
              <div className="btn-row">
                <Link className="btn" to={`/exceptions?run_id=${run.id}`}>Open exception queue</Link>
                <button className="btn" disabled={reprocess.isPending} onClick={() => reprocess.mutate()}>Reprocess quarantined</button>
              </div>
            </div>
            <table>
              <tbody>
                {Object.entries(ex.open_exceptions_by_rule ?? {}).sort((a, b) => b[1] - a[1]).map(([rule, n]) => (
                  <tr key={rule}><td><Link to={`/exceptions?run_id=${run.id}&rule_id=${rule}`}><code>{rule}</code></Link></td><td className="num">{n}</td></tr>
                ))}
                {Object.keys(ex.open_exceptions_by_rule ?? {}).length === 0 && <tr><td className="empty">No open exceptions.</td></tr>}
              </tbody>
            </table>
          </div>
          <div className="panel small muted">
            Stage timings: {Object.entries(run.timings).map(([k, v]) => `${k} ${(v * 1000).toFixed(0)} ms`).join(' - ')}
          </div>
        </>
      )}
    </>
  )
}
