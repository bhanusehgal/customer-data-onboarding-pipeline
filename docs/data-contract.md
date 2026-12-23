# Data contract

The canonical schema is the contract between the customer's systems and the risk platform. It is
declared in `backend/config/canonical_schema.yaml`, and everything downstream reads it at runtime: both
mappers, the portal's target list, type validation, required-field checks and storage.

## Entities

### customer (natural key `source_customer_id`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `source_customer_id` | string | yes | The customer's own ID as delivered by the CRM, e.g. `CUST-00012` |
| `legal_name` | string | yes | |
| `email` | email | yes | Lowercased, validated |
| `phone` | phone | | E.164 (`+14155550100`) |
| `country` | country | yes | ISO 3166-1 alpha-2 |
| `industry` | string | | |
| `created_at` | datetime | yes | ISO 8601 UTC |
| `status` | enum | yes | `active`, `churned`, `prospect` |
| `contract_tier` | enum | | `starter`, `growth`, `enterprise` (added by CR-1) |

Every loaded customer also gets a platform `customer_id` (`cus_…`, derived deterministically from the
source ID). It is the join key for every other entity.

### invoice (natural key `invoice_id`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `invoice_id` | string | yes | |
| `customer_ref` | customer_ref | yes | Any customer key (ID in any format, or email), resolved to `customer_id` |
| `amount_cents` | integer | yes | Minor units. Mapping decides whether the source is major or minor units. |
| `currency` | currency | yes | ISO 4217 |
| `issued_at` | datetime | yes | |
| `due_at` | datetime | | |
| `status` | enum | yes | `paid`, `open`, `void`, `overdue` |

### support_ticket (natural key `ticket_id`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `ticket_id` | string | yes | |
| `customer_ref` | customer_ref | yes | Often only the requester's email |
| `opened_at` | datetime | yes | |
| `closed_at` | datetime | | |
| `priority` | enum | yes | `low`, `medium`, `high`, `urgent` (`P1`…`P4` map here) |
| `category` | string | | |
| `status` | enum | yes | `open`, `pending`, `solved`, `closed` |

### usage_event (natural key `event_id`, added by CR-1)

| Field | Type | Required |
|---|---|---|
| `event_id` | string | yes |
| `customer_ref` | customer_ref | yes |
| `event_type` | enum (`api_call`, `export`, `seat_added`, `login`) | yes |
| `occurred_at` | datetime | yes |
| `quantity` | integer | yes |

## Field definition

```yaml
status:
  type: enum                 # string | email | phone | country | currency | datetime | integer
                             # | decimal | enum | customer_ref | boolean
  required: true
  description: Lifecycle status of the account.       # shown to reviewers and to the model
  synonyms: [state, account status, lifecycle]        # header names that mean this field
  values: [active, churned, prospect]
  value_synonyms:                                      # source values that mean each canonical value
    active: [active, live, current, a]
```

`synonyms` and `value_synonyms` are the cheapest way to improve mapping on a new customer: they feed
the heuristic directly, and they are included in the model's prompt.

## Sources (`backend/config/sources/*.yaml`)

```yaml
name: billing
display_name: Billing (REST API)
entity: invoice              # which canonical entity this source feeds
connector:
  type: rest                 # csv | xlsx | json | jsonl | rest
  options:
    base_url_env: BILLING_API_BASE_URL
    path: /mock/billing/invoices
    page_size: 50
    records_key: data
    next_page_key: next_page
    auth_header_env: BILLING_API_TOKEN   # sent as "Authorization: Bearer …" when set
load_order: 2                # reprocess order: parents (customers) first
```

File connector options include `encoding`, `delimiter` (CSV), `sheet` and `header_detection: auto` (XLSX)
and `records_key` (JSON). Nested JSON is flattened to dotted keys (`customer.ref`).

## How to add things

| Change | Steps |
|---|---|
| A canonical field | Add it to the entity in `canonical_schema.yaml`. No migration. Existing mappings keep working, and the next proposal for each source considers the new field. |
| A canonical entity | Add it with a `natural_key`. Use type `customer_ref` to link it to customers. |
| A source in a known format | Add `config/sources/<name>.yaml` and restart the API (configuration is cached). It then appears in the portal and the API. |
| A file format | Write a parser with `@register_parser(".ext")` in `app/connectors/files.py` that returns a list of flat dicts. |
| A transform | Add a function with `@transform(name, description, args_model, target_types)` in `app/transforms/library.py`. Both mappers and the review UI pick it up from the catalog. |
| A business rule | Add it to `config/rules/business_rules.yaml` (see [validation-rules.md](validation-rules.md)). |

[change-request.md](change-request.md) walks through three of these on a live project.

## Compatibility

- Adding an **optional** field or an entity is backward compatible.
- Making a field **required**, or narrowing its type or enum, quarantines records that passed before.
  Run the evaluation first and tell the customer before changing it.
- Renaming a canonical field means a new mapping version for every source that uses it. Prefer adding a
  field and deprecating the old one.
