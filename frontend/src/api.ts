import type {
  Alert, ExceptionItem, MappingSpec, Profile, Run, Schema, SourceInfo, TransformDef,
} from './types'

const API_KEY = import.meta.env.VITE_API_KEY as string | undefined

export class ApiError extends Error {
  status: number
  details: unknown
  constructor(status: number, message: string, details?: unknown) {
    super(message)
    this.status = status
    this.details = details
  }
}

async function request<T>(method: string, path: string, body?: unknown, idempotent = false): Promise<T> {
  const headers: Record<string, string> = {}
  if (API_KEY) headers['X-API-Key'] = API_KEY
  // Every mutating call carries an Idempotency-Key, so a double click or a network retry is harmless.
  if (idempotent) headers['Idempotency-Key'] = crypto.randomUUID()
  let payload: BodyInit | undefined
  if (body instanceof FormData) payload = body
  else if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  const res = await fetch(path, { method, headers, body: payload })
  const text = await res.text()
  const data = text ? JSON.parse(text) : null
  if (!res.ok) {
    const detail = data?.detail
    const message = typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map((d: { msg: string }) => d.msg).join('; ') : res.statusText
    throw new ApiError(res.status, message, data?.details)
  }
  return data as T
}

const get = <T,>(p: string) => request<T>('GET', p)
const post = <T,>(p: string, body?: unknown) => request<T>('POST', p, body, true)

export const api = {
  sources: () => get<SourceInfo[]>('/api/sources'),
  upload: (source: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return post<Run>(`/api/sources/${source}/uploads`, fd)
  },
  pull: (source: string) => post<Run>(`/api/sources/${source}/pull`),
  runs: (source?: string) => get<Run[]>(`/api/runs${source ? `?source=${source}` : ''}`),
  run: (id: string) => get<Run>(`/api/runs/${id}`),
  profile: (id: string) => get<Profile>(`/api/runs/${id}/profile`),
  propose: (id: string, mode?: string) => post<MappingSpec>(`/api/runs/${id}/propose`, mode ? { mode } : {}),
  execute: (id: string, mapping_id?: string) => post<Record<string, unknown>>(`/api/runs/${id}/execute`, mapping_id ? { mapping_id } : {}),
  mappings: (source?: string) => get<MappingSpec[]>(`/api/mappings${source ? `?source=${source}` : ''}`),
  mapping: (id: string) => get<MappingSpec>(`/api/mappings/${id}`),
  patchMapping: (id: string, fields: Record<string, unknown>[]) => request<MappingSpec>('PATCH', `/api/mappings/${id}`, { fields }, true),
  approve: (id: string, approved_by: string, force = false) => post<MappingSpec>(`/api/mappings/${id}/approve`, { approved_by, force }),
  rejectMapping: (id: string) => post<MappingSpec>(`/api/mappings/${id}/reject`),
  diff: (id: string, against?: string) => get<{
    from_version: number | null; to_version: number
    added: { source_column: string; target_field: string }[]; removed: { source_column: string; target_field: string }[]
    changed: { source_column: string; from: { target_field: string; transform: unknown }; to: { target_field: string; transform: unknown } }[]
  }>(`/api/mappings/${id}/diff${against ? `?against=${against}` : ''}`),
  schema: () => get<Schema>('/api/schema'),
  transforms: () => get<TransformDef[]>('/api/transforms'),
  exceptions: (params: Record<string, string | undefined>) => {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== '') as [string, string][])
    return get<{ total: number; items: ExceptionItem[] }>(`/api/exceptions?${q}`)
  },
  exceptionDetail: (id: number) => get<ExceptionItem & { record: { row_number: number; raw: Record<string, unknown>; candidate: Record<string, unknown> } }>(`/api/exceptions/${id}`),
  applyFix: (id: number) => post<ExceptionItem>(`/api/exceptions/${id}/apply-fix`, { by: 'portal-user' }),
  editException: (id: number, field: string, value: unknown) => post<ExceptionItem>(`/api/exceptions/${id}/edit`, { field, value, by: 'portal-user' }),
  ignoreException: (id: number) => post<ExceptionItem>(`/api/exceptions/${id}/ignore`, { by: 'portal-user' }),
  bulkApply: (rule_id: string, run_id?: string) => post<{ applied: number; skipped: number }>('/api/exceptions/bulk-apply', { rule_id, run_id }),
  reprocess: (body: { run_id?: string; source?: string } = {}) => post<{ reprocessed: number; loaded: number; still_quarantined: number }>('/api/exceptions/reprocess', body),
  drift: (source: string) => get<{ source: string; latest: Run['drift']; latest_run_id: string; history: { run_id: string; created_at: string; fingerprint_hash: string; drift_detected: boolean; blocking: boolean; summary: string | null }[] }>(`/api/drift/${source}`),
  canonical: (entity: string, limit = 100) => get<{ total: number; items: { natural_key: string; customer_id: string | null; data: Record<string, unknown>; flags: string[]; version: number; source: string }[] }>(`/api/canonical/${entity}?limit=${limit}`),
  stats: () => get<Record<string, number>>('/api/stats'),
  alerts: () => get<Alert[]>('/api/alerts'),
  evalLatest: () => get<EvalReport>('/api/eval/latest'),
  health: () => get<{ status: string; env: string; mapper_mode: string }>('/healthz'),
}

export interface EvalScenario {
  scenario: string
  mode: string
  description: string
  mapping: { total: { columns: number; correct: number; accuracy: number; flagged: number; silent_errors: number; wrong_flagged: number } ; by_source: Record<string, { details: { column: string; proposed: string | null; truth: string | null; correct: boolean; flagged: boolean; confidence: number }[] }> }
  validation: { defects: number; caught_exact_rule: number; coverage: number; coverage_any: number; by_type: Record<string, { total: number; exact: number; any: number }>; after_reprocess: { coverage: number } }
  correction: { quarantined_before: number; quarantined_after: number; fixes_applied: number; correction_rate: number; manual_root_rows: number; cascaded_rows: number }
  onboarding: { wall_clock_s: number; mapping_decisions: number; fixes_reviewed: number; manual_exceptions_left: number; est_reviewer_minutes: number }
}

export interface EvalReport {
  generated_at: string
  modes: string[]
  scenarios: EvalScenario[]
  drift: { mode: string; detection_score: number; checks: Record<string, boolean>; remap: { accuracy: number }; recovery: { decisions: number; seconds: number }; impacted_fields: { target_field: string; change: string; detail: string; required: boolean }[] }[]
}
