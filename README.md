# Customer Data Onboarding Pipeline

An onboarding and integration pipeline for a (fictional) risk platform. A new enterprise customer sends
data from three systems with mismatched schemas, missing fields, inconsistent customer IDs and almost no
documentation:

| System | Delivered as | What's wrong with it |
|---|---|---|
| CRM | CSV export | `Cust #` = `CUST-00012`, mixed date formats, country names *and* codes, blank emails, duplicates |
| Billing | paginated REST API (JSON) | nested `customer.ref` = `12`, amounts as `"1,204.50"` strings, epoch dates, `usd`/`dollars`, intermittent 500/429 |
| Support | XLSX export | banner rows above the header, the requester's email is the only customer key, priorities `P1`/`urgent`, closed before opened |

The pipeline profiles each source and proposes a mapping onto a canonical schema, explaining the
mappings it is unsure of. A person reviews and approves the mapping. Deterministic validation then
loads the clean records and queues the rest with a reason and a suggested fix. Schema drift on later
deliveries is detected and explained.

![Mapping review](docs/images/02-mapping-review.png)

## What it does

- **Onboarding portal** (React): upload a file or pull from the API, then step through profile, mapping
  review, and validate & load. It also has an exception queue, a version history for mappings, a drift
  report, a canonical data browser and an evaluation dashboard.
- **The model proposes; code decides.** Claude (or an offline heuristic, or both merged) proposes, for
  each column, a target field, a transform *chosen by name from a whitelist*, a confidence and a
  rationale. It never writes code or touches data values. Uncertain mappings are flagged, and approval
  is refused until each one has been reviewed. See [mapping-and-llm.md](docs/mapping-and-llm.md).
- **Versioned, reviewable mappings.** Approved mapping versions are immutable. Each records its approver
  and its diff from the previous version, and each run records the version it used.
- **Deterministic validation.** Checks cover types, required fields, referential integrity (through
  cross-system identity resolution), duplicates and business rules written in a sandboxed YAML
  expression language. Valid records are upserted into canonical tables. Invalid ones go to an
  **exception queue** with the rule, the reason and, where it is safe, a suggested fix that can be
  applied one at a time or in bulk, followed by a reprocess. See
  [validation-rules.md](docs/validation-rules.md).
- **Schema drift detection.** Every delivery is fingerprinted (columns, inferred types, null bands).
  Renamed, removed, added and retyped columns are mapped back to the canonical fields they affect.
  Drift that touches a required field blocks the run until a new mapping version is approved.
- **Production concerns.** A REST API with OpenAPI docs, `Idempotency-Key` support on every mutating
  call, content-hash deduplication of uploads, idempotent upserts, retries with backoff on the source
  API, structured JSON logs carrying correlation and run IDs, Prometheus metrics, alerts (log +
  webhook), Postgres with Alembic migrations, Docker and CI. See [deployment-vpc.md](docs/deployment-vpc.md)
  and [runbook.md](docs/runbook.md).
- **Evaluation.** Seeded generators produce intentionally messy scenarios (abbreviated, non-English,
  ambiguous and drifted schemas, unit traps) with labelled ground truth. A harness scores mapping
  accuracy, validation coverage, correction rate and onboarding effort. See
  [evaluation.md](docs/evaluation.md).
- **Change request.** A fourth source, a new canonical field and a cross-entity rule arrived mid-project.
  They were delivered with 15 lines of application code; everything else was configuration. See
  [change-request.md](docs/change-request.md).

## Results (offline heuristic mapper)

| Scenario | Mapping accuracy | Wrong but unflagged | Validation coverage (after reprocess) | Reviewer decisions |
|---|---|---|---|---|
| baseline | 100% (26/26) | 0 | 90.0% (96.0%) | 3 |
| abbreviated headers | 100% (24/24) | 0 | 90.7% (96.3%) | 4 |
| non-English headers | 84.6% (22/26) | 0 | 93.9% (98.0%) | 19 |
| ambiguous / decoys / unit trap | 100% (28/28) | 0 | 92.5% (94.3%) | 9 |
| change request (4th source) | 100% (24/24) | 0 | 100% (100%) | 3 |

Drift detection on the v2 schema: 6/6 checks correct, and the re-mapping is 100% accurate. Every wrong
mapping is flagged for review, so none can be approved without someone looking at it. The full report,
with assumptions and per-defect coverage, is in [eval/reports/latest.md](eval/reports/latest.md). The
Claude and hybrid modes are implemented but are **not** included in the committed report. Run
`make eval-hybrid` with credentials to add them.

## Quick start

Requirements: Python 3.11+ and Node 22+ (Docker optional).

```bash
make setup          # venv + backend deps + frontend deps
make api            # API on http://127.0.0.1:8000  (OpenAPI docs at /docs)
make portal         # portal on http://127.0.0.1:5173
```

Without `make` (e.g. Windows PowerShell):

```bash
python -m venv backend/.venv
backend/.venv/Scripts/python -m pip install -e "backend[dev]"      # bin/ instead of Scripts/ on macOS/Linux
cd backend && .venv/Scripts/python -m uvicorn app.main:app --port 8000
cd frontend && npm ci && npm run dev
```

Then, in the portal:
1. On **Sources & runs**, drop `data/samples/crm_customers.csv` onto the CRM card.
2. Open **Mapping review**, click **Propose mapping**, read the flagged rows, then accept or edit and approve.
3. Open **Validate & load** and click **Run**.
4. Pull Billing from the mock API and upload `data/samples/support_tickets.xlsx` the same way.
5. In the **Exception queue**, apply the suggested fixes and click **Reprocess**.
6. Upload `data/samples/drifted_v2/crm_customers.csv` to see a blocking drift report.

The mapper runs in `hybrid` mode by default (Claude plus heuristic). Without Claude credentials it falls
back to the heuristic and says so in the proposal. To use Claude, run `ant auth login` or set
`ANTHROPIC_API_KEY`. To stay fully offline, set `MAPPER_MODE=heuristic`. All settings are listed in
[.env.example](.env.example).

```bash
make test           # 49 tests, offline
make eval           # regenerates eval/reports/latest.{md,json}
docker compose up --build   # Postgres + API + portal on http://localhost:8080
```

## Architecture

```
 Connectors: CSV | XLSX | JSON | JSONL | REST (pagination, retry, Retry-After)
      │ raw records, flattened, values untouched
      ▼
 Profiler ──► schema fingerprint ──► Drift detector (vs the approved mapping's fingerprint)
      │
      ▼
 Mapper:  heuristic (names, synonyms, value patterns) ─┐
          Claude (masked profile → structured output) ─┴─► merged proposal + confidence + rationale
      │
      ▼
 Human review in portal ──► MappingSpec vN (approved, immutable, diffable)
      │
      ▼
 Whitelisted transforms ──► Identity resolution (customer crosswalk) ──► Validation
      ├── valid   ──► canonical records (idempotent upsert on natural key)
      └── invalid ──► exception queue (rule, reason, suggested fix) ──► fix ──► reprocess
 Cross-cutting: Idempotency-Key middleware · structlog JSON · Prometheus /metrics · alerts → webhook
```

Read more in [docs/architecture.md](docs/architecture.md).

## Repository layout

```
backend/
  app/              FastAPI app: connectors, profiling, mapping, transforms, identity,
                    validation, exceptions, drift, pipeline orchestrator, observability, API
  config/           canonical_schema.yaml · sources/*.yaml · rules/business_rules.yaml
  alembic/          migrations (Postgres in a VPC)
  tests/            unit + end-to-end tests (offline)
frontend/           React + TypeScript portal (Vite, TanStack Query)
data/generator/     seeded messy-data generator with ground-truth labels
data/samples/       generated datasets (baseline at the root, one folder per scenario)
eval/               scenarios, harness and committed reports
docs/               architecture, data contract, LLM design, rules, VPC deployment, runbook, ADRs
```

## Documentation

| Doc | What's in it |
|---|---|
| [architecture.md](docs/architecture.md) | Components, run lifecycle, data model, design choices |
| [data-contract.md](docs/data-contract.md) | Canonical schema, source configs, how to add a field or source |
| [mapping-and-llm.md](docs/mapping-and-llm.md) | What the model may and may not do, prompt, masking, merge, fallback, cost |
| [validation-rules.md](docs/validation-rules.md) | Every rule, its severity and its suggested fix; the rule language |
| [deployment-vpc.md](docs/deployment-vpc.md) | Moving from the sample environment to a customer's private cloud |
| [runbook.md](docs/runbook.md) | Logs, metrics, alerts and what to do about each; replays and retries |
| [evaluation.md](docs/evaluation.md) | Metrics, scenarios, results and their limits |
| [change-request.md](docs/change-request.md) | The mid-project change and what it cost |
| [docs/adr/](docs/adr) | Decisions: the LLM only proposes, the storage model, idempotency |
| `GET /docs` | Live OpenAPI reference |

## Screenshots

| | |
|---|---|
| ![Overview](docs/images/01-overview.png) | ![Run results](docs/images/03-run-results.png) |
| ![Exception queue](docs/images/04-exception-queue.png) | ![Drift](docs/images/05-drift-run.png) |
| ![Mapping versions](docs/images/07-mapping-versions.png) | ![Evaluation](docs/images/08-evaluation.png) |

All companies, people and records in this repository are synthetic.
