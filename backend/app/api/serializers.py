"""Plain-dict serializers for API responses."""
from __future__ import annotations

from typing import Any

from app.catalog import load_canonical_schema
from app.exceptions.queue import is_actionable
from app.models import Alert, CanonicalRecord, ExceptionRecord, MappingSpec, Run


def iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def run_out(run: Run, include_profile: bool = False) -> dict[str, Any]:
    out = {
        "id": run.id, "source": run.source, "entity": run.entity, "status": run.status, "origin": run.origin,
        "filename": run.filename, "record_count": run.record_count, "fingerprint_hash": run.fingerprint_hash[:12],
        "drift": run.drift, "mapping_spec_id": run.mapping_spec_id, "summary": run.summary, "timings": run.timings,
        "error": run.error, "created_at": iso(run.created_at), "updated_at": iso(run.updated_at),
    }
    if include_profile:
        out["profile"] = run.profile
    return out


def spec_out(spec: MappingSpec) -> dict[str, Any]:
    entity = load_canonical_schema().entity(spec.entity)
    mapped = {f["target_field"] for f in spec.fields if f.get("target_field") and f.get("status") != "rejected"}
    return {
        "id": spec.id, "source": spec.source, "entity": spec.entity, "version": spec.version, "status": spec.status,
        "mapper_mode": spec.mapper_mode, "fields": spec.fields, "fingerprint_hash": spec.fingerprint_hash[:12],
        "created_from_run_id": spec.created_from_run_id, "parent_id": spec.parent_id, "notes": spec.notes,
        "created_at": iso(spec.created_at), "approved_by": spec.approved_by, "approved_at": iso(spec.approved_at),
        "unmapped_targets": [{"field": f.name, "required": f.required} for f in entity.fields.values() if f.name not in mapped],
        "review_pending": sum(1 for f in spec.fields if f.get("needs_review") and not f.get("reviewed")),
    }


def exception_out(e: ExceptionRecord) -> dict[str, Any]:
    return {
        "id": e.id, "run_id": e.run_id, "staged_record_id": e.staged_record_id, "source": e.source, "entity": e.entity,
        "record_ref": e.record_ref, "rule_id": e.rule_id, "severity": e.severity, "field": e.field, "reason": e.reason,
        "suggested_fix": e.suggested_fix, "fix_available": is_actionable(e.suggested_fix), "status": e.status,
        "resolution": e.resolution, "created_at": iso(e.created_at), "resolved_at": iso(e.resolved_at),
    }


def canonical_out(r: CanonicalRecord) -> dict[str, Any]:
    return {"entity": r.entity, "natural_key": r.natural_key, "customer_id": r.customer_id, "data": r.data,
            "flags": r.flags, "version": r.version, "source": r.source, "run_id": r.run_id, "updated_at": iso(r.updated_at)}


def alert_out(a: Alert) -> dict[str, Any]:
    return {"id": a.id, "kind": a.kind, "severity": a.severity, "message": a.message, "context": a.context,
            "run_id": a.run_id, "delivered": a.delivered, "created_at": iso(a.created_at)}
