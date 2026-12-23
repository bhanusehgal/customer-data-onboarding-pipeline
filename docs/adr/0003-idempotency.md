# ADR 0003: Idempotency at three layers

**Status:** accepted

## Context

Uploads come from browsers on flaky networks, from scripts that retry, and from schedulers that
sometimes fire twice. A retried "execute" must not load records twice, and a retried upload must not
create a second run that then also gets executed.

## Decision

1. **HTTP layer.** Every mutating request may send `Idempotency-Key`. The middleware stores
   `(key, method, path, request hash) → status, body` for 24 hours.
   - The same key with the same request replays the stored response and adds the header
     `idempotent-replayed: true`.
   - The same key with a different request returns `409`.
   - A key whose first request is still running returns `409` ("in progress"), using a placeholder row
     written before the handler runs.
   - `5xx` responses are not stored, so a retry after a server error really retries.
   - Multipart boundaries are removed before hashing, so a browser retry of the same file matches.
   - The portal sends a fresh key on every mutating call.
2. **Domain layer.** An upload whose content hash equals an earlier run's for the same source returns
   that run. Executing a completed run again with the same mapping version returns the stored result.
3. **Data layer.** Canonical writes are upserts on `(entity, natural_key)` with a content-hash
   comparison. The crosswalk is unique on `(key_type, key)`.

## Consequences

- Any one layer is enough to stop duplicate data. Together they also stop duplicate *work* and
  confusing duplicate runs in the portal.
- With several API replicas, the placeholder row needs a database with real row locking (Postgres)
  for the "in progress" check to hold across replicas.
- Tests cover replay, mismatch (409), upload deduplication and repeated execution.
