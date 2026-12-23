export type Transform = { name: string; args: Record<string, unknown> } | null

export interface MappingField {
  source_column: string
  target_field: string | null
  transform: Transform
  confidence: number
  needs_review: boolean
  reviewed?: boolean
  rationale: string
  alternatives: { target_field: string; score?: number }[]
  proposer: 'heuristic' | 'llm' | 'hybrid'
  notes: string[]
  status: 'proposed' | 'accepted' | 'edited' | 'rejected'
}

export interface MappingSpec {
  id: string
  source: string
  entity: string
  version: number
  status: 'draft' | 'approved' | 'superseded' | 'rejected'
  mapper_mode: string
  fields: MappingField[]
  fingerprint_hash: string
  created_from_run_id: string | null
  parent_id: string | null
  notes: string | null
  created_at: string
  approved_by: string | null
  approved_at: string | null
  unmapped_targets: { field: string; required: boolean }[]
  review_pending: number
}

export interface DriftImpact {
  target_field: string
  source_column: string
  change: 'renamed' | 'removed' | 'type_changed'
  detail: string
  required: boolean
  suggestion: { source_column: string } | null
}

export interface DriftReport {
  detected: boolean
  blocking?: boolean
  summary: string
  added?: string[]
  removed?: string[]
  renamed?: { from: string; to: string; score: number }[]
  type_changed?: { column: string; from: string; to: string }[]
  impacted_fields?: DriftImpact[]
  against_version?: number | null
}

export interface ExecutionSummary {
  records: number
  loaded: number
  quarantined: number
  ignored: number
  exception_rate: number
  inserted?: number
  updated?: number
  unchanged?: number
  warnings?: number
  exceptions_by_rule?: Record<string, number>
  open_exceptions_by_rule?: Record<string, number>
  mapping_version?: number
}

export interface Run {
  id: string
  source: string
  entity: string
  status: string
  origin: string
  filename: string | null
  record_count: number
  fingerprint_hash: string
  drift: DriftReport | null
  mapping_spec_id: string | null
  summary: {
    connector?: { pages: number; requests: number; retries: number }
    proposal?: {
      spec_id: string
      version: number
      requested_mode: string
      fallback_reason?: string
      questions_for_customer?: string[]
      llm?: { model: string; input_tokens: number; output_tokens: number; latency_s: number; est_cost_usd: number; cached: boolean }
    }
    execution?: ExecutionSummary
  }
  timings: Record<string, number>
  error: string | null
  created_at: string
  deduplicated?: boolean
}

export interface ColumnProfile {
  name: string
  inferred_type: string
  type_scores: Record<string, number>
  null_count: number
  null_pct: number
  distinct_count: number
  samples: string[]
  top_values: [string, number][]
  date_formats: { format: string; match: number }[]
  patterns: Record<string, number>
  numeric?: { min: number; max: number; mean: number }
}

export interface Profile {
  run_id: string
  source: string
  record_count: number
  column_count: number
  columns: ColumnProfile[]
}

export interface Fix {
  action: string
  field?: string
  value?: unknown
  fields?: string[]
  customer_id?: string
  confidence?: string
  note?: string | null
}

export interface ExceptionItem {
  id: number
  run_id: string
  source: string
  entity: string
  record_ref: string
  rule_id: string
  severity: 'error' | 'warn'
  field: string | null
  reason: string
  suggested_fix: Fix | null
  fix_available: boolean
  status: string
  resolution: Record<string, unknown> | null
  created_at: string
}

export interface SourceInfo {
  name: string
  display_name: string
  entity: string
  connector: string
  load_order: number
  latest_run: Run | null
  approved_mapping: { id: string; version: number } | null
}

export interface Alert {
  id: number
  kind: string
  severity: 'info' | 'warning' | 'critical'
  message: string
  run_id: string | null
  created_at: string
}

export interface FieldDef {
  name: string
  type: string
  required: boolean
  description: string
  values?: string[] | null
}

export interface Schema {
  version: number
  entities: Record<string, { name: string; description: string; natural_key: string[]; fields: Record<string, FieldDef> }>
}

export interface TransformDef {
  name: string
  description: string
  target_types: string[]
  args_schema: { properties?: Record<string, { description?: string; default?: unknown; enum?: string[] }> }
}
