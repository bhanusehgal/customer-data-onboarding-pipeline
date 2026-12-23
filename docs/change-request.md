# Mid-project change request CR-1

> *"We're adding product usage events as a fourth source. They come as JSON Lines from
> our event pipeline. We also need each customer's plan (`contract_tier`) in the canonical
> model, and usage from starter-plan customers must be rejected: they have no API access,
> so it means something is mis-provisioned."*

It arrived after three sources were live with approved mappings. It asks for three
kinds of change at once:

| Ask | Kind of change |
|---|---|
| A 4th source in a 4th format (JSONL, nested, epoch-millisecond timestamps) | new connector + new source |
| `customer.contract_tier`, fed by a new CRM column `Plan Tier` | schema extension on a live entity |
| Reject usage from starter-plan customers | new cross-entity business rule |

## What changed

Compare the tags `v1-pre-change-request` and `v2-change-request`:

```
git diff --stat v1-pre-change-request v2-change-request -- . ':!data/samples' ':!data/ground_truth' ':!eval/reports'
```

| File | +/- | What |
|---|---|---|
| `backend/app/connectors/files.py` | +15 | JSONL parser, registered for `.jsonl` / `.ndjson` |
| `backend/config/sources/usage.yaml` | +8 | the new source (entity, connector, load order) |
| `backend/config/canonical_schema.yaml` | +45 | `customer.contract_tier` plus the new `usage_event` entity |
| `backend/config/rules/business_rules.yaml` | +15 | `USAGE_PLAN_ALLOWS_API`, `USAGE_QUANTITY_POSITIVE` |
| `backend/tests/test_change_request.py` | +32 | end-to-end tests for the change |
| `data/generator/generate.py`, `eval/…` | +94 / −3 | test data and an eval scenario for the change |

**Application code: 15 lines added in one file. Lines changed in the orchestrator, validation
engine, mappers, identity resolution, API, storage or portal: 0.** No database migration
either: canonical records are JSON documents keyed by `(entity, natural_key)`
(see [ADR 0002](adr/0002-storage.md)).

## Why it needed so little

- **Connectors are a registry.** A parser registers its file extensions, and the upload path
  dispatches on extension, so a new format is one function.
- **The canonical schema is data.** The heuristic mapper, the model prompt, type validation,
  required-field checks, the portal's target dropdown and canonical storage all read
  `canonical_schema.yaml` at runtime. Adding `contract_tier` with `synonyms` and
  `value_synonyms` made it mappable straight away: the heuristic maps `Plan Tier` to
  `contract_tier` with a `map_enum` transform without any code change.
- **Business rules are a sandboxed expression language.** The cross-entity rule uses the
  existing `count_related()` helper, which counts canonical records belonging to the
  same resolved customer:

  ```yaml
  - id: USAGE_PLAN_ALLOWS_API
    entity: usage_event
    check: "count_related('customer', contract_tier='starter') == 0"
  ```

- **Identity resolution is shared.** Usage events reference `CUST-00012`, which resolves
  through the same crosswalk as billing's `12` and support's email addresses.
- **The portal is schema-driven.** The new source card, its mapping review and its
  exceptions appeared with no frontend change.

## How existing customers move over

1. The CRM's next export includes `Plan Tier`. Drift detection reports it as an *added
   column*, which is **not blocking**: the approved v1 mapping still covers every required
   field, so loads keep running while the new column is ignored.
2. An analyst proposes CRM mapping **v2** from the new export. `Plan Tier → contract_tier` is proposed
   (with a `map_enum` transform), and the portal shows the v1 → v2 diff, so the review focuses on what changed. Once
   approved, v2 is used from the next run onward, and every run records which version it used.
3. The usage source is onboarded like any other: upload, profile, propose, review, approve, run.

## Verification

- `backend/tests/test_change_request.py`:
  - the new field is proposed;
  - the usage source loads end to end;
  - starter-plan usage and negative quantities are rejected;
  - the original CRM export still loads exactly as before (49 loaded, 14 quarantined).
- `eval/scenarios/change_request.yaml` runs in the evaluation harness. Heuristic mode gets
  100% mapping accuracy and 100% validation coverage on the new defect types (see
  [evaluation.md](evaluation.md)).
