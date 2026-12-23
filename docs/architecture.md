# Architecture

## Goals that shaped it

1. **Nothing reaches canonical tables without a deterministic check.** The model helps with the
   ambiguous part of onboarding, which is working out what a column *means*. It plays no part in what
   gets loaded.
2. **Every decision is reviewable.** Mappings are versioned and approved by a named person. Exceptions
   carry the rule, the reason and the raw record. Runs record the mapping version they used.
3. **Onboarding a new source or field is configuration.** Connectors, the canonical schema, transforms
   and business rules are all registries or YAML (see [change-request.md](change-request.md)).
4. **It works offline.** Tests, CI and the evaluation run without network access or API spend.

## Components

| Component | Code | Role |
|---|---|---|
| Connectors | `app/connectors/` | Parse CSV, XLSX (header-row detection), JSON and JSONL. Pull paginated REST with retries. Output flat dicts with values as delivered. |
| Mock billing API | `app/mock_api/billing.py` | Stands in for the customer's API: pagination, plus optional injected 500s and 429s with `Retry-After`. |
| Profiler | `app/profiling/profiler.py` | Per column: inferred type with scores, null %, distinct count, samples, top values, candidate date formats, patterns. Also produces the schema fingerprint. |
| Drift detector | `app/drift/detector.py` | Compares a fingerprint with the approved mapping's: renamed (fuzzy name + type), removed, added and retyped columns, mapped to the canonical fields they affect. |
| Mappers | `app/mapping/` | Heuristic proposer, Claude proposer, and the merge that combines them. A versioned registry holds drafts, approval, supersession and diffs. |
| Transforms | `app/transforms/library.py` | Whitelisted, deterministic functions with pydantic-validated arguments. A failure produces an error and a suggestion; values are never silently coerced. |
| Identity resolution | `app/identity/resolver.py` | A crosswalk from every customer key seen (normalized IDs, emails) to a platform `customer_id`. Domain-only matches are proposed, never auto-linked. |
| Validation | `app/validation/` | Required fields, types, duplicates, and business rules in a sandboxed expression language. |
| Processor / orchestrator | `app/pipeline/` | The run state machine. Routes valid records to canonical upserts and invalid ones to exceptions. Reprocesses fixed records. |
| Exception queue | `app/exceptions/queue.py` | Apply fix, edit value, ignore, bulk apply by rule. Fixes patch the staged record and nothing more. |
| Idempotency | `app/idempotency.py` | ASGI middleware that stores responses per `Idempotency-Key`. |
| Observability | `app/observability/` | structlog JSON logs, Prometheus metrics, alerts (database record, log line and optional webhook). |
| API | `app/api/` | FastAPI routers. OpenAPI is served at `/docs`. |
| Portal | `frontend/` | React + TypeScript + TanStack Query. |

## Run lifecycle

```
upload / pull ──► profiled ──► proposed ──► (mapping approved) ──► completed
                     │                                         └──► failed            (unexpected error, alert)
                     └── drift on a required field ──► blocked_drift  (until a new version is approved)
```

1. **Ingest.** The file is parsed (or the API is pulled) and stored as `staged_records` holding the raw
   values. An upload whose content hash matches an earlier run returns that run instead of a new one.
2. **Profile and fingerprint.** If the source has an approved mapping, drift is computed straight away
   and shown on the run.
3. **Propose.** The configured mapper creates a **draft** `MappingSpec` whose parent is the previous
   approved version, so the portal can show what changed between them.
4. **Review and approve.** Approval is refused while a required field is unmapped or a flagged field is
   unreviewed (`force` exists for the evaluation harness and is recorded). Approval supersedes the
   previous version.
5. **Execute.** Each staged record goes through *transform → identity → validate → route*. Valid
   records are upserted into `canonical_records` on `(entity, natural_key)`, so re-running loads
   nothing twice. Each issue becomes an `exceptions` row. Running again with the same mapping returns
   the stored result.
6. **Fix and reprocess.** Fixes patch the staged record's candidate. Reprocess re-validates quarantined
   records source by source in `load_order` (customers first), so invoices and tickets whose customer
   was just fixed now resolve.

## Data model

| Table | Holds |
|---|---|
| `runs` | One delivery: source, file or pull, content hash, profile, fingerprint, drift report, mapping used, summary, stage timings |
| `staged_records` | Raw record, transformed candidate, status (`pending` / `loaded` / `quarantined` / `ignored`) |
| `mapping_specs` | Versioned field mappings: status, approver, parent version, fingerprint, proposer metadata |
| `exceptions` | Rule, severity, field, reason, suggested fix, status (`open` / `fixed` / `ignored` / `superseded`) |
| `canonical_records` | Canonical JSON documents by `(entity, natural_key)`, plus `customer_id`, flags, version and content hash |
| `customer_crosswalk` | `(key_type, key)` → `customer_id` |
| `idempotency_keys`, `alerts`, `llm_cache` | Supporting tables |

Canonical data is stored as JSON documents, not one table per entity, so adding a field or an entity
needs no migration. [ADR 0002](adr/0002-storage.md) covers the trade-off and when to change it.

## Design choices

- **Transforms are named, not generated.** A mapping is data, such as
  `{"name": "parse_date", "args": {"formats": ["%m/%d/%Y"]}}`, and can be diffed, reviewed and
  replayed. See [ADR 0001](adr/0001-llm-proposes-only.md).
- **Transforms fail loudly.** `parse_date` tries only the approved formats. A value that matches none
  becomes a `TRANSFORM_FAILED` exception suggesting the format that would work. `currency_code`
  uppercases codes but does not translate `dollars`; that becomes a suggested fix a person accepts.
- **Identity is tiered and conservative.** Normalized ID first, then exact email, then email domain.
  A domain match is never applied automatically, because a colleague's address and a shared mailbox
  look alike. It becomes `IDENTITY_DOMAIN_MATCH` with a `link_customer` fix to review.
- **Business rules always run.** Even when a record already failed something else, the remaining
  rules run so the reviewer sees every problem at once. The exception is a rule whose fields already
  errored.
- **Warnings load.** Rules with `severity: warn` let the record load and flag it, and the exception can
  be acknowledged.
