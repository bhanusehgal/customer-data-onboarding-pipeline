# Runbook

## Logs

Logs are JSON on stdout (`LOG_JSON=true`), one event per line, written with structlog. Every line in a
request carries `correlation_id`, which is taken from the `x-correlation-id` request header or generated,
and returned in the response header. Pipeline events also carry `run_id`, `source` and `stage`.

```json
{"event": "run_executed", "loaded": 135, "quarantined": 42, "run_id": "9f…", "source": "billing",
 "correlation_id": "4c1e…", "path": "/api/runs/9f…/execute", "level": "info", "timestamp": "2026-12-22T10:04:11Z"}
```

| Event | When |
|---|---|
| `startup` | API start (environment, mapper mode, database kind) |
| `run_ingested` | A file was parsed or the API pulled (record count, drift summary) |
| `run_executed` | A run finished validating and loading (loaded, quarantined) |
| `run_failed` | Unexpected error during execute (with stack trace) |
| `rest_retry` | A source API call failed and is being retried (attempt, error, page) |
| `llm_mapping_proposed` | A model proposal finished (model, tokens, estimated cost, latency) |
| `llm_unavailable_fallback` | The model couldn't be used, so the heuristic ran instead (reason) |
| `alert`, `alert_delivery_failed` | An alert fired; the webhook post failed |

Useful queries:
- Everything about one run: `run_id = "<id>"`
- One user action from the portal: `correlation_id = "<id>"` (the `x-correlation-id` response header)
- Stage timings are stored on the run (`GET /api/runs/{id}` → `timings`) and exported as
  `onboarding_stage_seconds`.

## Metrics (`GET /metrics`, Prometheus)

| Metric | Labels | Watch for |
|---|---|---|
| `onboarding_runs_total` | source, status | `status="failed"` or `"blocked_drift"` increasing |
| `onboarding_records_total` | source, outcome (loaded / quarantined / …) | Quarantine share rising across deliveries |
| `onboarding_exceptions_total` | source, rule_id, severity | A rule suddenly spiking usually means drift or an upstream change |
| `onboarding_stage_seconds` | stage | Execute time growing with file size |
| `onboarding_connector_retries_total` | source | A sustained rise means the source API is degraded |
| `onboarding_drift_detected_total` | source, blocking | Any `blocking="true"` |
| `onboarding_idempotent_replays_total` | | A high rate means a client is retrying more than it should |
| `onboarding_llm_latency_seconds`, `onboarding_llm_tokens_total{direction}`, `onboarding_llm_cost_usd_total` | | Spend and latency of mapping proposals |
| `onboarding_alerts_total` | kind, severity | |

## Alerts

Every alert is stored (`GET /api/alerts`, shown on the portal's overview), logged, counted and, when
`ALERT_WEBHOOK_URL` is set, posted as a Slack-compatible JSON message.

| Alert | Severity | Meaning | What to do |
|---|---|---|---|
| `drift_blocking` | critical | A delivery changed a column that a **required** field is mapped from. The run is `blocked_drift`. | Open the run's drift report. If the change is expected (a renamed column), propose a new mapping from that run, review the diff and approve. Then execute. If it isn't expected, ask the customer before approving anything. |
| `drift_detected` | warning | Columns were added, or optional fields affected. The run can still execute. | Check the report. Re-map when convenient so new columns aren't ignored. |
| `high_exception_rate` | warning | More than `ALERT_EXCEPTION_RATE` (25%) of a run's records were quarantined | Open the exception queue filtered to the run and group by rule. One dominant rule usually has one cause: a date format to add to the mapping, or a bulk fix. Orphans clear once their customers load. |
| `run_failed` | critical | An unexpected error during execution. The run is `failed` and the API returned 500. | Search the logs by `run_id` for the stack trace. Staged data is intact, and executing again is safe because loads are idempotent. |
| `connector_retry_exhausted` | critical | The source API kept failing (5xx/429) through all `HTTP_RETRY_ATTEMPTS`. The pull returned 502. | Check the source's status and credentials (`BILLING_API_TOKEN`). Retry the pull later. Nothing partial was stored. |
| `llm_unavailable` | info | A proposal fell back to the heuristic: no credentials, an API error or a refusal | Nothing is broken, but expect more flagged fields. Check credentials and the reason in the proposal's metadata. |

## Common procedures

**Re-running safely.** Every mutating endpoint accepts `Idempotency-Key`, and a scheduler should always
send one. Retrying with the same key returns the original response (header `idempotent-replayed: true`).
Re-uploading the same file returns the existing run. Executing a completed run again returns its stored
result. Loads are upserts, so even without any of these, nothing is duplicated.

**A run is blocked by drift.** Propose from *that* run (portal: Mapping review → Propose, or
`POST /api/runs/{id}/propose`), resolve the flagged fields, approve, then execute. The old version
becomes `superseded`. Runs keep the version they used.

**The exception queue is large.** Work it by rule, not by row:
1. Apply the bulk fixes (swapped dates, exact duplicates, alias corrections).
2. Fix the customers.
3. Reprocess. Orphan invoices and tickets resolve once their customers load.
4. What remains needs the customer, so export the list with reasons for them.

**Rolling back a mapping.** Approved versions are immutable. To go back, propose a new version that
matches the old one, using the diff view, and approve it. Do not edit the database.

**Rotating credentials.** Update the secret and restart the API. The Claude client and source API
headers are built per request from the environment.

**Health.** `GET /healthz` returns the environment and mapper mode, and needs no auth. A database
outage surfaces as 500s and `run_failed` alerts.
