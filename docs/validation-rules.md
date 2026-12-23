# Validation rules and the exception queue

Validation is deterministic and runs only after a mapping has been approved. Each staged record goes
through these steps:

```
transform (approved mapping) → identity resolution → required → types → duplicates → business rules
```

A record with no `error` issues is upserted into the canonical store. A record with any error is
**quarantined**, and every issue becomes an exception carrying the rule, the field, a plain-language
reason and, when one is safe, a **suggested fix**. `warn` issues let the record load with a flag.

## Built-in checks

| Rule | Severity | Fires when | Suggested fix |
|---|---|---|---|
| `TRANSFORM_FAILED` | error | A value can't be converted by the approved transform: a date in no approved format, an amount that isn't a number, a value missing from the enum mapping, an unknown country | A date that parses with another format gets a `set` fix to the parsed value, and the note says which format to add to the mapping. Unknown countries and enum values get the nearest match. |
| `REQUIRED_MISSING` | error | A required canonical field is empty after transforms | none (needs a value from the source) |
| `TYPE_INVALID` | error | The value doesn't satisfy the canonical type (email, ISO-2 country, ISO-4217 currency, enum, …) | `name at domain.com` → `name@domain.com`. Country and currency aliases (`dollars` → `USD`) are suggested, never applied silently. |
| `DUPLICATE_EXACT` | error | Same natural key, same content as an earlier row | `drop_record` |
| `DUPLICATE_CONFLICT` | error | Same natural key, different content | none (someone has to choose) |
| `REFERENTIAL_ORPHAN` | error | `customer_ref` matches no known customer | none. If the customer is itself quarantined, fix it and reprocess: the orphan clears on its own. |
| `IDENTITY_DOMAIN_MATCH` | error | No ID or email match, but the email domain belongs to exactly one customer | `link_customer` to that customer (proposed, never applied automatically) |
| `AMBIGUOUS_CUSTOMER_MATCH` | error | The domain belongs to several customers | none (choose the customer) |

## Business rules (`backend/config/rules/business_rules.yaml`)

| Rule | Entity | Severity | Check | Fix |
|---|---|---|---|---|
| `INVOICE_DUE_AFTER_ISSUE` | invoice | error | `due_at >= issued_at` | swap the two dates |
| `INVOICE_AMOUNT_NON_NEGATIVE` | invoice | error | `amount_cents >= 0` | note: credit notes go through another feed |
| `INVOICE_AMOUNT_REASONABLE` | invoice | warn | `amount_cents <= 100000000` | flags a possible cents/units mix-up |
| `TICKET_CLOSED_AFTER_OPENED` | support_ticket | error | `closed_at >= opened_at` | swap the two timestamps |
| `TICKET_CLOSED_STATUS_HAS_CLOSED_AT` | support_ticket | warn | solved/closed tickets have `closed_at` | none |
| `CUSTOMER_CREATED_NOT_IN_FUTURE` | customer | error | `created_at <= now()` | note: likely a day/month swap |
| `USAGE_PLAN_ALLOWS_API` | usage_event | error | `count_related('customer', contract_tier='starter') == 0` | note: confirm the plan (added by CR-1) |
| `USAGE_QUANTITY_POSITIVE` | usage_event | error | `quantity >= 1` | none (added by CR-1) |

### Writing a rule

```yaml
- id: INVOICE_DUE_AFTER_ISSUE          # stable id, shown in the queue and in metrics
  entity: invoice
  description: Due date cannot be before the issue date.
  when: "due_at is not None and issued_at is not None"   # optional precondition
  check: "due_at >= issued_at"                            # must be true
  severity: error                                         # error | warn
  fix: {swap: [issued_at, due_at], note: "Dates look swapped."}  # optional: set / swap / note
```

Expressions are parsed with Python's `ast` and every node is checked against a whitelist before
anything is evaluated. Allowed: field names, literals (including lists), comparisons
(`==`, `<`, `in`, `is None`, …), `and`/`or`/`not`, unary minus, and calls to `now()`, `len()`,
`lower()`, `abs()` and `count_related(entity, **filters)`. The last one counts canonical records of the
same resolved customer. Everything else is rejected when the rule is compiled, before the first record
is processed: arithmetic, attribute access, subscripts, lambdas, comprehensions, other function calls.
The test suite compiles every rule, so a typo fails CI.

Business rules run even when another check already failed, so the reviewer sees every problem in one
pass. They skip only rules whose fields already have an error.

## The exception queue

| Action | Effect |
|---|---|
| **Apply fix** | Applies the suggested `set` / `swap` / `set_many` / `link_customer` / `drop_record` to the staged record's candidate. The raw record is never changed. |
| **Edit** | Sets one field to a value typed by the reviewer, coerced to the field's canonical type. |
| **Ignore** | On an error: excludes the record from loading. On a warning: acknowledges it. |
| **Bulk apply** | Applies every available fix for one rule, optionally within one run. |
| **Reprocess** | Re-validates every quarantined record, source by source in `load_order` (customers first). Its open exceptions are marked `superseded`, and the record is evaluated from scratch. If it passes, it loads. If not, the remaining problems open as new exceptions. This is how orphan invoices clear once their customer is fixed. |

Applying a fix marks that exception `fixed` and changes only the candidate. Nothing is loaded until the
record passes every check on reprocess. Each resolved exception stores who resolved it and what they
did (`resolution`, `resolved_at`). Canonical records keep a `version` that increments on every change.
