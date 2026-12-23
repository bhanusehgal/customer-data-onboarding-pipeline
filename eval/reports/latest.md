# Evaluation report - 2026-12-23T05:46:00Z

Modes: heuristic. Scenarios generated with fixed seeds (see eval/scenarios).

## Summary

| Scenario | Mode | Mapping accuracy | Flagged for review | Silent errors | Validation coverage | Coverage after reprocess | Correction rate | Left: manual / cascade | Decisions | Est. reviewer min | Wall clock (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | heuristic | 100.0% (26/26) | 3 | 0 | 90.0% (45/50) | 96.0% | 49.5% | 27 / 23 | 3 | 91.0 | 1.99 |
| abbreviated | heuristic | 100.0% (24/24) | 4 | 0 | 90.7% (49/54) | 96.3% | 48.0% | 26 / 27 | 4 | 90.0 | 1.29 |
| non_english | heuristic | 84.6% (22/26) | 19 | 0 | 93.9% (46/49) | 98.0% | 50.5% | 27 / 20 | 19 | 107.0 | 1.23 |
| ambiguous | heuristic | 100.0% (28/28) | 9 | 0 | 92.5% (49/53) | 94.3% | 52.6% | 24 / 22 | 9 | 88.5 | 1.36 |
| change_request | heuristic | 100.0% (24/24) | 3 | 0 | 100.0% (31/31) | 100.0% | 39.5% | 20 / 26 | 3 | 65.8 | 1.01 |

## Drift detection (drifted_v2 vs baseline mapping)

- **heuristic**: detection score 100% (renamed, removed, type_changed, added, blocking, execution_blocked correct). Re-mapping accuracy 100%, 2 decisions, recovered in 0.11 s.

## Validation coverage by defect type

| Scenario | Mode | bad_date_format | dates_swapped | duplicate_conflict | duplicate_exact | future_date | identity_domain_only | invalid_country | invalid_currency | invalid_email | invalid_enum | missing_required | negative_amount | negative_quantity | orphan_reference | plan_violation | unparseable_amount |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | heuristic | 3/3 | 4/4 | 1/1 | 2/2 | 1/1 | 12/17 | 2/2 | 2/2 | 2/2 | 2/2 | 5/5 | 2/2 | - | 5/5 | - | 2/2 |
| abbreviated | heuristic | 3/3 | 4/4 | 1/1 | 2/2 | 1/1 | 16/21 | 2/2 | 2/2 | 2/2 | 2/2 | 5/5 | 2/2 | - | 5/5 | - | 2/2 |
| non_english | heuristic | 3/3 | 4/4 | 1/1 | 2/2 | 1/1 | 13/16 | 2/2 | 2/2 | 2/2 | 2/2 | 5/5 | 2/2 | - | 5/5 | - | 2/2 |
| ambiguous | heuristic | 3/3 | 4/4 | 1/1 | 2/2 | 1/1 | 16/20 | 2/2 | 2/2 | 2/2 | 2/2 | 5/5 | 2/2 | - | 5/5 | - | 2/2 |
| change_request | heuristic | 3/3 | 2/2 | 1/1 | 2/2 | 1/1 | - | 2/2 | 2/2 | 2/2 | - | 4/4 | 2/2 | 2/2 | 3/3 | 3/3 | 2/2 |

## Mapping mistakes

**non_english / heuristic**
- crm: `Branche` -> None (truth industry), flagged, confidence 0.558
- crm: `Bemerkung` -> industry (truth None), flagged, confidence 0.423
- support: `abierto` -> closed_at (truth opened_at), flagged, confidence 0.556
- support: `cerrado` -> opened_at (truth closed_at), flagged, confidence 0.664

## Assumptions

- Simulated reviewer fixes every flagged mapping (1 min each) and maps missing required fields; unflagged mistakes go through unnoticed.
- Accepting a suggested fix costs 0.25 min; each record still quarantined after fixes costs 3 min of manual work, except cascades (rows that only reference a customer who is still quarantined), which clear on reprocess once the customer is fixed.
- Validation coverage counts a defect as caught only if the expected rule fired on that exact row. 'First pass' is measured right after loading; some defects (e.g. a ticket from a colleague's address) first surface as REFERENTIAL_ORPHAN because their customer is itself quarantined, and show their own rule once the customer is fixed ('after reprocess').
