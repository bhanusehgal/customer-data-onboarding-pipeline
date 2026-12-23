# ADR 0001: The model proposes mappings; it never transforms data

**Status:** accepted

## Context

Mapping undocumented columns is where onboarding time goes. A language model is good at reading
`Ctry`, `inv_dt` or `Fecha de apertura` and saying what they mean. It is not a safe place to put the
logic that changes a risk platform's data. That logic has to be reproducible, auditable and identical
on every retry, and a customer's security review has to be able to reason about it.

## Decision

- For each column the model returns only `target_field`, a transform **name** from a fixed catalog,
  that transform's **arguments**, a confidence, a rationale and alternatives. This is a structured
  output validated against a pydantic schema.
- Transform names and arguments are checked against the catalog. An unknown name or invalid arguments
  falls back to the heuristic's transform and flags the field. A target that does not exist is dropped.
- A proposal is a **draft**. Nothing runs until a named person approves it, and approval is refused
  while any flagged field is unreviewed.
- The model gets a **masked profile**: column names, types, null rates and masked samples. Free-text
  values are reduced to shape, so `Jane Doe` becomes `Xxxx Xxx`. Categorical values and dates are kept
  because their meaning is the evidence. It never sees whole records.
- With no credentials, an API error or a refusal, the heuristic proposer is used and the proposal
  records why.

## Consequences

- Mapping quality depends on the model, but data correctness does not. The worst a bad proposal can
  do is mislead a reviewer, which is why confidence and rationale are shown and disagreement with the
  heuristic lowers confidence.
- A new kind of transformation needs code: one new function in the library, reviewed like any other
  change. We accept that.
- The pipeline is fully usable offline and in customer environments that allow no LLM egress.
