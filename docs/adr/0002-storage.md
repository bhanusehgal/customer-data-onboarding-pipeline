# ADR 0002: SQLite in the sample environment, Postgres in a VPC, canonical records as JSON documents

**Status:** accepted (changes the original plan)

## Context

The sample environment has to run on a laptop with no services. A customer deployment needs a managed,
backed-up database. The canonical schema will change during onboarding (see the change request), and
every change to per-entity tables would need a migration, a deploy and a backfill.

The original plan was one table per canonical entity, with Alembic migrations for each new field.

## Decision

- SQLAlchemy 2.0 ORM using only portable types (`JSON`, `String`, `DateTime`, `Integer`). `DB_URL`
  selects SQLite or Postgres (`postgresql+psycopg://…`).
- Canonical records go in **one table**, `canonical_records(entity, natural_key, customer_id, data
  JSON, flags, version, content_hash)`, unique on `(entity, natural_key)`. The canonical schema in YAML
  is the contract, and validation enforces it before anything is written.
- Alembic manages the *platform* tables (`backend/alembic/`). Production sets `AUTO_CREATE_SCHEMA=false`
  and runs `alembic upgrade head`. CI checks that the migrations match the models, on SQLite and on
  Postgres.

## Consequences

- Adding a canonical field or entity needs no migration. The change request shows this.
- Downstream consumers that want typed columns read through views or an export job. On Postgres the
  column becomes `JSONB` with expression indexes on hot fields (`data->>'email'`). If a consumer needs
  real foreign keys, materialize per-entity tables from this store. That is a reporting concern, not
  an onboarding one.
- Upserts compare `content_hash`, so re-running a load reports `unchanged` and writes nothing.
