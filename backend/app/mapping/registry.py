"""Versioned mapping specs: drafts are editable, approved versions are immutable."""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.catalog import load_canonical_schema
from app.models import MappingSpec, utcnow
from app.transforms.library import TransformSpecError, validate_spec


class MappingError(Exception):
    def __init__(self, message: str, status: int = 400, details: Any = None):
        super().__init__(message)
        self.message, self.status, self.details = message, status, details


def next_version(session: Session, source: str) -> int:
    current = session.scalar(select(func.max(MappingSpec.version)).where(MappingSpec.source == source))
    return (current or 0) + 1


def latest_approved(session: Session, source: str) -> MappingSpec | None:
    return session.scalars(
        select(MappingSpec).where(MappingSpec.source == source, MappingSpec.status == "approved")
        .order_by(MappingSpec.version.desc())
    ).first()


def create_draft(session: Session, *, source: str, entity: str, fields: list[dict[str, Any]], fingerprint: list,
                 fingerprint_hash: str, mapper_mode: str, run_id: str | None, notes: str | None = None) -> MappingSpec:
    parent = latest_approved(session, source)
    spec = MappingSpec(source=source, entity=entity, version=next_version(session, source), status="draft",
                       fields=fields, fingerprint=fingerprint, fingerprint_hash=fingerprint_hash,
                       mapper_mode=mapper_mode, created_from_run_id=run_id, parent_id=parent.id if parent else None,
                       notes=notes)
    session.add(spec)
    session.flush()
    return spec


ALLOWED_STATUS = {"proposed", "accepted", "edited", "rejected"}


def update_draft(session: Session, spec: MappingSpec, field_updates: list[dict[str, Any]]) -> MappingSpec:
    """Apply reviewer decisions. Each update: {source_column, status?, target_field?, transform?}."""
    if spec.status != "draft":
        raise MappingError(f"Mapping v{spec.version} is {spec.status}; approved mappings are immutable. "
                           "Create a new version instead.", 409)
    entity = load_canonical_schema().entity(spec.entity)
    fields = [dict(f) for f in spec.fields]
    index = {f["source_column"]: f for f in fields}
    for upd in field_updates:
        col = upd.get("source_column")
        if col not in index:
            raise MappingError(f"Unknown source column '{col}'", 422)
        f = index[col]
        changed = False
        if "target_field" in upd:
            tgt = upd["target_field"]
            if tgt is not None and tgt not in entity.fields:
                raise MappingError(f"'{tgt}' is not a field of {spec.entity}", 422)
            changed |= tgt != f.get("target_field")
            f["target_field"] = tgt
            if tgt is None:
                f["transform"] = None
        if "transform" in upd and f.get("target_field"):
            try:
                spec_t = validate_spec(upd["transform"])
            except TransformSpecError as exc:
                raise MappingError(str(exc), 422) from exc
            changed |= spec_t != f.get("transform")
            f["transform"] = spec_t
        status = upd.get("status") or ("edited" if changed else f.get("status", "proposed"))
        if status not in ALLOWED_STATUS:
            raise MappingError(f"Invalid status '{status}'", 422)
        f["status"] = "edited" if changed and status == "accepted" else status
        if f["status"] in ("accepted", "edited", "rejected"):
            f["reviewed"] = True
    # one column per target
    seen: dict[str, str] = {}
    for f in fields:
        t = f.get("target_field")
        if t and f.get("status") != "rejected":
            if t in seen:
                raise MappingError(f"Both '{seen[t]}' and '{f['source_column']}' map to {t}", 422)
            seen[t] = f["source_column"]
    spec.fields = fields
    return spec


def approval_problems(spec: MappingSpec) -> list[str]:
    entity = load_canonical_schema().entity(spec.entity)
    active = {f["target_field"] for f in spec.fields if f.get("target_field") and f.get("status") != "rejected"}
    problems = [f"required field '{r}' is not mapped" for r in entity.required_fields if r not in active]
    pending = [f["source_column"] for f in spec.fields if f.get("needs_review") and not f.get("reviewed")]
    if pending:
        problems.append(f"{len(pending)} uncertain mapping(s) not yet reviewed: {', '.join(pending)}")
    return problems


def approve(session: Session, spec: MappingSpec, approved_by: str, force: bool = False) -> MappingSpec:
    if spec.status != "draft":
        raise MappingError(f"Mapping v{spec.version} is already {spec.status}", 409)
    problems = approval_problems(spec)
    if problems and not force:
        raise MappingError("Mapping cannot be approved yet", 422, problems)
    if problems:  # forced: keep an audit trail of what was overridden
        override = f"Force-approved by {approved_by} despite: {json.dumps(problems, default=str)}"
        spec.notes = f"{spec.notes}\n{override}" if spec.notes else override
    for f in spec.fields:
        if f.get("status") == "proposed":
            f["status"] = "accepted"
    spec.fields = [dict(f) for f in spec.fields]
    prev = latest_approved(session, spec.source)
    if prev is not None:
        prev.status = "superseded"
    spec.status = "approved"
    spec.approved_by = approved_by
    spec.approved_at = utcnow()
    session.flush()
    return spec


def active_fields(spec: MappingSpec) -> list[dict[str, Any]]:
    return [f for f in spec.fields if f.get("target_field") and f.get("status") != "rejected"]


def diff(old: MappingSpec | None, new: MappingSpec) -> dict[str, Any]:
    o = {f["source_column"]: f for f in (active_fields(old) if old else [])}
    n = {f["source_column"]: f for f in active_fields(new)}
    added = [n[c] for c in n if c not in o]
    removed = [o[c] for c in o if c not in n]
    changed = []
    for c in n:
        if c in o and (n[c]["target_field"] != o[c]["target_field"] or n[c].get("transform") != o[c].get("transform")):
            changed.append({"source_column": c, "from": {"target_field": o[c]["target_field"], "transform": o[c].get("transform")},
                            "to": {"target_field": n[c]["target_field"], "transform": n[c].get("transform")}})
    return {"from_version": old.version if old else None, "to_version": new.version,
            "added": added, "removed": removed, "changed": changed}
