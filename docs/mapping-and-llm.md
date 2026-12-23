# Mapping and the role of the model

The model is used for one job: **reading column names and samples and proposing what each column means
and which transform to use.** It does not write code, does not see whole records, does not change values
and cannot approve anything. [ADR 0001](adr/0001-llm-proposes-only.md) gives the reasoning.

## Mapper modes (`MAPPER_MODE`)

| Mode | What runs | When to use it |
|---|---|---|
| `heuristic` | Rule-based proposer only | Offline, CI, customer environments with no LLM egress |
| `llm` | Claude only | Rarely: comparing models |
| `hybrid` (default) | Both, merged | Normal use. The heuristic is a second opinion and the fallback. |

Any failure in `llm` or `hybrid` mode falls back to the heuristic: missing credentials, an API or
network error, a refusal, or no parsed output. The proposal's metadata records `fallback_reason`, the
portal shows it, and an `llm_unavailable` alert (severity info) is raised.

## The heuristic proposer (`app/mapping/heuristic.py`)

- **Name score.** Headers are normalized (case, punctuation, CamelCase) and abbreviations expanded
  (`acct`, `cust`, `amt`, `ccy`, `dt`, …). The result is fuzzy-matched against each canonical field's
  name and `synonyms`.
- **Type score.** The profiler's type scores for the column are compared with the field's type.
  Enum fields also check what share of values match `values`/`value_synonyms`.
- Score = 0.55·name + 0.45·type. Assignment is greedy and one-to-one with a cutoff of 0.42. A column
  that lost a close contest has its confidence lowered and is flagged.
- **Transform suggestion** comes from the profile: which date formats parse the samples, epoch seconds
  or milliseconds, decimal separator, whether an integer amount is in cents. An integer amount column
  whose name doesn't say "cents" is always flagged, because whole units versus cents cannot be decided
  from the values alone.

## The Claude proposer (`app/mapping/llm.py`)

- **Call.** `client.beta.messages.parse(model="claude-opus-5-5", output_format=LlmMappingProposal,
  output_config={"effort": "medium"}, max_tokens=16000)`, through the official `anthropic` SDK. The
  response is validated against a pydantic schema.
- **Refusal fallback.** With `LLM_REFUSAL_FALLBACK=true` (the default), the request opts in to
  server-side fallbacks (`betas=["server-side-fallback-2026-07-01"], fallbacks="default"`). If the model
  declines, a fallback model answers instead of the request failing. A refusal that still happens
  falls back to the heuristic.
- **Input.** The canonical entity (field names, types, descriptions, enum values), the transform
  catalog with each transform's argument schema, and a masked column profile.
- **Masking.** Free-text samples keep only their shape: letters become `x`/`X` and digits `9`, so
  `jane.doe@acme.com` becomes `xxxx.xxx@xxxx.xxx`. Two kinds of value are sent as delivered because
  they carry the meaning: categorical text columns (≤ 12 distinct values, such as statuses and
  priorities), and dates, epochs and decimals. Everything else is masked: emails, phone numbers, IDs,
  integers and free text with more than 12 distinct values. Tests check this. One caveat: a
  low-cardinality column of names, for example in a 10-row sample, would count as categorical. For
  very small samples, set `MAPPER_MODE=heuristic` or review the profile first.
- **Output per column.** `target_field | null`, `transform_name`, `transform_args_json`, `confidence`,
  `rationale`, `alternatives`, plus `questions_for_customer` for the whole source.
- **Caching.** Results are cached in `llm_cache` by (source, schema fingerprint, canonical entity,
  model, prompt version). Re-proposing for an unchanged schema costs nothing. A schema change, prompt
  change or model change misses the cache.
- **Cost.** Token usage and an estimated cost are logged per call and exported as
  `onboarding_llm_tokens_total` and `onboarding_llm_cost_usd_total`. One proposal for a 10-column
  source sends a few thousand input tokens.
- **Credentials.** On a developer machine, run `ant auth login`. On a server, set `ANTHROPIC_API_KEY`
  from the secret store. In a VPC, see [deployment-vpc.md](deployment-vpc.md#llm-options).

## Validation of model output (`app/mapping/merge.py`)

1. A target field that doesn't exist in the entity is dropped, and the column becomes unmapped and
   flagged.
2. The transform name and arguments are checked against the catalog. If either is invalid, the
   heuristic's transform is used for that column and the column is flagged with a note.
3. If two columns claim the same target, the higher-confidence one keeps it and the other is flagged.

## Merging (hybrid)

| Case | Result |
|---|---|
| Both proposers agree on the target | Model's transform, confidence = max(both) + 0.05 |
| Same target, different transforms | Model's transform, the rule-based one noted, flagged if either side was unsure |
| They disagree (including one says "unmapped") | Model's choice is kept, heuristic's choice is listed as an alternative, confidence capped at 0.70, flagged |
| The model skipped the column | Heuristic's proposal, flagged |

A field is **flagged** (`needs_review`) when its confidence is below `REVIEW_CONFIDENCE_THRESHOLD`
(0.75), when the proposers disagree, when a transform needed a substitute, or when the heuristic marks
it ambiguous.

## Review

The portal shows each column with its samples, proposed target, transform, a confidence bar, the
rationale and alternatives. The reviewer can accept, reject, choose another target or edit the transform
as JSON. Edits are validated against the catalog on save. Approval is refused while a required field is
unmapped or a flagged field has not been reviewed. A forced approval exists for automation and is written
into the mapping's notes.

## Measured quality

Results for the heuristic are in [evaluation.md](evaluation.md): 100% on English, abbreviated and
ambiguous headers, and 84.6% on non-English headers, with every miss flagged. Hybrid mode costs money,
so it has **not** been run for the committed report. Run `make eval-hybrid` after `ant auth login` to
add it. The cases where we expect the model to help most are non-English headers and the
cents-or-units trap.
