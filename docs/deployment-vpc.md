# From the sample environment to a customer's private cloud

The sample environment runs on one machine with SQLite, local uploads, the bundled mock billing API
and optional calls to the Claude API. A customer deployment runs the same image inside the customer's
VPC. Only configuration changes.

| Concern | Sample environment | Customer VPC |
|---|---|---|
| Runtime | `uvicorn` on a laptop | The `Dockerfile` image on ECS/Fargate, GKE/EKS/AKS or a VM. Stateless, so it scales horizontally. |
| Database | SQLite file | Managed Postgres (RDS / Cloud SQL / Azure Database). `DB_URL=postgresql+psycopg://…`, `AUTO_CREATE_SCHEMA=false`, `alembic upgrade head` as a release step. |
| Uploads | `backend/uploads/` | A volume, or object storage (S3/GCS/Blob) mounted or synced. Encrypted at rest with a lifecycle policy. |
| Billing source | In-process mock (`BILLING_API_BASE_URL=inprocess`) | The customer's real endpoint, with `BILLING_API_TOKEN` from the secret manager |
| Secrets | `.env` | AWS Secrets Manager / GCP Secret Manager / Azure Key Vault, injected as environment variables |
| Model | Claude API from the developer's machine | See [LLM options](#llm-options) |
| Auth | none | `API_KEY` at minimum. Normally behind the customer's SSO proxy (OIDC) and an internal load balancer. |
| Logs | Console | JSON to stdout, collected into CloudWatch / Cloud Logging / Azure Monitor |
| Metrics | `/metrics` | Scraped by Prometheus, or the cloud's managed equivalent |
| Alerts | Log and the `alerts` table | Plus `ALERT_WEBHOOK_URL` to Slack, Teams or PagerDuty (through an Events API bridge) |

## Reference topology

```
          customer network (private subnets only)
 ┌──────────────────────────────────────────────────────────────────┐
 │  internal ALB / ingress (TLS, SSO)                               │
 │      ├── portal (nginx, static)                                  │
 │      └── api (2+ replicas) ──► Postgres (multi-AZ, PITR backups) │
 │               │            ──► object storage (uploads)          │
 │               │            ──► secret manager                    │
 │               ├──► customer's billing API (in-VPC or private link)│
 │               └──► Claude: Bedrock / Vertex endpoint in the       │
 │                    customer's account, or none (heuristic mode)   │
 │  egress allowlist: only the endpoints above                      │
 └──────────────────────────────────────────────────────────────────┘
```

`docker-compose.yml` is a small version of this stack (Postgres, a migration job, the API and the
portal behind nginx) and is useful for checking a release locally.

## LLM options

What goes to the model is a masked column profile: header names, types, null rates, value shapes and
categorical values. No records are sent (see [mapping-and-llm.md](mapping-and-llm.md)). Even so, many
customers want no data leaving their boundary at all. There are three options:

1. **Claude inside the customer's cloud account.** Use Claude on Amazon Bedrock or Google Cloud
   Vertex AI through a private endpoint, so traffic and billing stay in the customer's account. The code
   currently constructs the first-party `anthropic.Anthropic()` client in `app/mapping/llm.py`.
   Switching to Bedrock or Vertex means building the provider's client from the `anthropic` SDK there
   and setting `LLM_MODEL` to that platform's model ID. Check that the features used (structured
   outputs, `effort`, server-side refusal fallbacks) are available on that platform, and set
   `LLM_REFUSAL_FALLBACK=false` where server-side fallbacks are not.
2. **Claude API with an egress allowlist** to `api.anthropic.com` only, where the customer's policy
   allows it.
3. **No model**: `MAPPER_MODE=heuristic`. Every feature works. Reviewers make more decisions on
   unfamiliar or non-English headers (19 versus 3 in the evaluation).

## Rollout plan

1. **Infrastructure.** Provision Postgres, storage, secrets and the container service with Terraform
   or Helm. Keep the images in the customer's registry.
2. **Release job.** Run `alembic upgrade head` (it is idempotent), then roll the API. `GET /healthz` is
   the readiness check.
3. **Configuration.** Copy `config/` and adapt the canonical schema and rules for this customer. Commit
   it to the customer's config repository, so schema changes go through review like code.
4. **Dry run.** Onboard a *sample* export of each source and compare the mapping proposals with the
   customer's data dictionary, where one exists. Run `eval/run_eval.py` against the customer's rules.
5. **First real load.** Approve the mappings (approval is named and timestamped), run them and work the
   exception queue with the customer's data owner.
6. **Scheduled deliveries.** A scheduler (cron, EventBridge, Cloud Scheduler) calls
   `POST /api/sources/{s}/pull` or uploads files, then `POST /api/runs/{id}/execute`, always with an
   `Idempotency-Key` derived from the delivery (for example `billing-2026-12-22`). Drift on a
   required field blocks the run and raises a critical alert. The scheduler never auto-approves a
   mapping.

## Go-live checklist

- [ ] `ENV=production`, `API_KEY` set, the portal behind SSO, CORS limited to the portal's origin
- [ ] Postgres with backups and point-in-time recovery, and a restore tested
- [ ] `AUTO_CREATE_SCHEMA=false`. Migrations run in the release job.
- [ ] Secrets from the secret manager only. No `.env` in the image (`.dockerignore` excludes it).
- [ ] `/metrics` reachable only from the monitoring network (nginx doesn't expose it)
- [ ] Alert webhook tested with a forced drift (upload a file with a required column removed)
- [ ] Egress allowlist matches the chosen LLM option
- [ ] Sample data and the mock billing API removed from the image, or `BILLING_API_BASE_URL` set to the real endpoint
- [ ] Data retention agreed for `uploads/`, `staged_records` and `exceptions`, which hold raw customer data
- [ ] Runbook ([runbook.md](runbook.md)) handed over, with an owner for the exception queue

## Scaling beyond this

The API processes a run synchronously in the request. That is fine for exports of thousands to low
hundreds of thousands of rows. For larger deliveries, move `execute` and `reprocess` onto a worker
queue (Celery, RQ, or a cloud queue with a container job) and return `202 Accepted` with the run ID.
Run statuses, idempotency keys and upserts already support that change. Stream large files instead of
reading them into memory, and batch canonical upserts.
