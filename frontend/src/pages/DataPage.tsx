import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api'

export default function DataPage() {
  const schema = useQuery({ queryKey: ['schema'], queryFn: api.schema })
  const [entity, setEntity] = useState('customer')
  const data = useQuery({ queryKey: ['canonical', entity], queryFn: () => api.canonical(entity, 200) })
  const fields = Object.keys(schema.data?.entities[entity]?.fields ?? {})
  const cols = entity === 'customer' ? fields : [...fields, 'customer_id']
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Canonical data</h1>
          <div className="sub">Validated records in the canonical schema. Writes are upserts on the natural key, so retries and re-runs never create duplicates.</div>
        </div>
        <select value={entity} onChange={(e) => setEntity(e.target.value)}>
          {Object.keys(schema.data?.entities ?? {}).map((e) => <option key={e}>{e}</option>)}
        </select>
      </div>
      <div className="panel flush" style={{ overflowX: 'auto' }}>
        <table>
          <thead><tr>{cols.map((c) => <th key={c}>{c}</th>)}<th>flags</th><th className="num">ver</th></tr></thead>
          <tbody>
            {data.data?.items.map((r) => (
              <tr key={r.natural_key}>
                {cols.map((c) => <td key={c} className="small">{r.data[c] == null ? <span className="muted">-</span> : String(r.data[c])}</td>)}
                <td>{r.flags.map((f) => <span key={f} className="chip warn">{f}</span>)}</td>
                <td className="num">{r.version}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {data.data && <div className="empty">{data.data.items.length} of {data.data.total} records</div>}
      </div>
    </>
  )
}
