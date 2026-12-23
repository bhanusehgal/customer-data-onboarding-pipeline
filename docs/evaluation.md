# Evaluation

`eval/run_eval.py` onboards each scenario end to end, exactly as a user would through the API:
ingest, profile, propose, simulated review, approve, execute, fix and reprocess. It then scores the
result against ground truth written by the data generator.

```bash
make eval                       # heuristic mode, all scenarios + drift → eval/reports/latest.{md,json}
python eval/run_eval.py --quick # CI smoke run: baseline only, fails below 90% accuracy or coverage
make eval-hybrid                # adds Claude (costs money; needs `ant auth login` or ANTHROPIC_API_KEY)
```

## Scenarios (`eval/scenarios/`)

Each scenario is a seeded generator config. It produces CRM, billing and support files (plus usage for
CR-1), the true column mapping and a label for every injected defect: source, row, defect type and field.

| Scenario | What makes it hard |
|---|---|
| `baseline` | Abbreviated headers with punctuation, `CUST-` IDs in the CRM but bare numbers in billing, mixed country styles, epoch dates, `"1,204.50"` amounts, a banner row above the XLSX header |
| `abbreviated` | Legacy terse names (`cid`, `nm`, `cc`, `crt_dt`, `amt_c`), amounts already in cents, `P1`–`P4` priorities |
| `non_english` | German CRM headers with day-first dates, Spanish billing and support |
| `ambiguous` | Decoys: two email columns, two date columns, a parent-account ID, tax next to total, and an "amount" that is secretly in cents |
| `change_request` | CR-1: a fourth source (JSONL, nested, millisecond epochs) and a new CRM column |
| `drifted_v2` | The baseline CRM three weeks later: a renamed column, a dropped column, a retyped column, a new column |

Every scenario injects the same families of defect: bad date formats, swapped dates, exact and
conflicting duplicates, future dates, missing required values, invalid emails, countries, currencies and
enums, negative and unparseable amounts, orphan references, and tickets that can only be matched by email
domain.

## Metrics

| Metric | Definition |
|---|---|
| **Mapping accuracy** | Columns whose proposed target equals ground truth, including correctly leaving decoys unmapped, divided by all columns |
| **Flagged / silent errors** | Of the wrong proposals, how many were flagged for review and how many were not. A silent error is the dangerous kind: a reviewer could approve it without noticing. |
| **Validation coverage** | Injected defects where the *expected* rule fired on the *exact* row, divided by all injected defects. Measured after the first load and again after the fix-and-reprocess rounds. |
| **Correction rate** | Exceptions resolved by accepting the suggested fix, divided by all exceptions raised |
| **Onboarding effort** | Reviewer decisions and an estimate of reviewer minutes (model below), plus wall-clock time of the automated part |

Simulated reviewer:
- Accepts confident fields.
- Corrects every flagged field from ground truth at 1 minute each, and maps any unmapped required field.
- Does not catch unflagged mistakes.
- Accepts each suggested fix at 0.25 minutes.
- Spends 3 minutes on each record still quarantined, except cascades (records whose only problem is a
  still-quarantined customer), which clear on reprocess.

## Results (heuristic mapper)

| Scenario | Mapping accuracy | Flagged | Silent errors | Coverage (first load → after reprocess) | Correction rate | Decisions | Est. reviewer minutes |
|---|---|---|---|---|---|---|---|
| baseline | 100.0% (26/26) | 3 | 0 | 90.0% → 96.0% | 49.5% | 3 | 91 |
| abbreviated | 100.0% (24/24) | 4 | 0 | 90.7% → 96.3% | 48.0% | 4 | 90 |
| non_english | 84.6% (22/26) | 19 | 0 | 93.9% → 98.0% | 50.5% | 19 | 107 |
| ambiguous | 100.0% (28/28) | 9 | 0 | 92.5% → 94.3% | 52.6% | 9 | 88.5 |
| change_request | 100.0% (24/24) | 3 | 0 | 100% → 100% | 39.5% | 3 | 66 |

**Drift** (`drifted_v2` against the approved baseline mapping): all six checks are correct (renamed,
removed, retyped, added, blocking, execution refused). The re-proposed mapping is 100% accurate with 2
reviewer decisions.

The full report, including per-defect coverage and every mapping mistake, is in
[eval/reports/latest.md](../eval/reports/latest.md). It is also on the portal's **Evaluation** page.

## Reading the results

- **No silent mapping errors.** All four mistakes, which were in the non-English scenario, were flagged,
  so none can be approved without someone looking at it. That matters more than the accuracy number.
  The price is 19 decisions instead of 3 or 4.
- **Coverage below 100% is almost all identity.** Tickets from a colleague's address at a known domain
  (`identity_domain_only`) are caught 12–16 times out of 16–21 on the first load. The misses show up first
  as `REFERENTIAL_ORPHAN` because the customer they belong to is itself quarantined. After the customer
  is fixed they surface with the right rule, which is the "after reprocess" figure. Every other defect
  family is at 100%.
- **Correction rate around 50%.** About half of all exceptions can be fixed with one click. Most of the
  rest are cascades that clear by themselves, and the remainder are real questions for the customer
  (missing values, conflicting duplicates, negative invoices).
- **Reviewer minutes are dominated by the manual exception tail**, not by mapping. Each scenario
  injects about 50 defects into roughly 360 records. Real deliveries will differ.

## Limits

- **The data is synthetic, and the generator and the heuristic were written by the same team.** The
  synonym lists cover the vocabulary in these scenarios. Expect lower heuristic accuracy on a real
  customer's headers. That is the case for hybrid mode, and the reason every miss must be flagged.
- **Hybrid and LLM modes are not in the committed report** because each run calls the Claude API.
  The harness supports them (`--modes heuristic,hybrid`), and the comparison is worth running before
  claiming the model's benefit.
- Onboarding time is a cost model, not a measurement with real reviewers.
