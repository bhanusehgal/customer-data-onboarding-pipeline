"""Exception queue actions: apply a suggested fix, edit a value, or ignore the record.
Fixes patch the staged candidate only; the record is re-validated on reprocess, so a
fix can never bypass validation."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.catalog import load_canonical_schema
from app.models import ExceptionRecord, StagedRecord, utcnow
from app.transforms.library import to_iso
from app.transforms.patterns import DATE_FORMATS, try_parse_date


class QueueError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


ACTIONABLE = {"set", "swap", "set_many", "drop_record", "link_customer"}


def is_actionable(fix: dict[str, Any] | None) -> bool:
    return bool(fix) and fix.get("action") in ACTIONABLE


def coerce_manual(entity_name: str, field: str, value: Any) -> Any:
    """Coerce a value typed by a reviewer into the canonical representation."""
    entity = load_canonical_schema().entity(entity_name)
    if field not in entity.fields:
        raise QueueError(f"'{field}' is not a field of {entity_name}", 422)
    f = entity.fields[field]
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    if f.type == "datetime":
        for fmt in ["iso", *DATE_FORMATS]:
            dt = try_parse_date(value, fmt)
            if dt:
                return to_iso(dt)
        raise QueueError(f"'{value}' is not a date I can read; use YYYY-MM-DD", 422)
    if f.type == "integer":
        try:
            return int(str(value).replace(",", ""))
        except ValueError as exc:
            raise QueueError(f"'{value}' is not an integer", 422) from exc
    if f.type in ("currency", "country"):
        return str(value).strip().upper()
    if f.type == "email":
        return str(value).strip().lower()
    return value


def _patch(rec: StagedRecord, field: str, value: Any) -> None:
    cand = dict(rec.candidate or {})
    cand[field] = value
    failed = [f for f in cand.get("_transform_failed", []) if f != field]
    if failed:
        cand["_transform_failed"] = failed
    else:
        cand.pop("_transform_failed", None)
    cand["_patched"] = sorted(set(cand.get("_patched", [])) | {field})
    rec.candidate = cand


def _resolve(exc: ExceptionRecord, status: str, resolution: dict[str, Any]) -> None:
    exc.status = status
    exc.resolution = resolution
    exc.resolved_at = utcnow()


def _ignore_record(session: Session, rec: StagedRecord, reason: str, by: str) -> None:
    rec.status = "ignored"
    for other in session.query(ExceptionRecord).filter(ExceptionRecord.staged_record_id == rec.id,
                                                       ExceptionRecord.status == "open"):
        _resolve(other, "ignored", {"action": "ignore_record", "by": by, "reason": reason})


def apply_fix(session: Session, exc: ExceptionRecord, by: str = "reviewer") -> ExceptionRecord:
    if exc.status != "open":
        raise QueueError(f"Exception {exc.id} is already {exc.status}", 409)
    fix = exc.suggested_fix
    if not is_actionable(fix):
        raise QueueError("This exception has no automatic fix; edit the value or ignore the record", 422)
    rec = session.get(StagedRecord, exc.staged_record_id)
    action = fix["action"]
    if action == "set":
        _patch(rec, fix["field"], fix["value"])
    elif action == "set_many":
        for k, v in fix["values"].items():
            _patch(rec, k, v)
    elif action == "swap":
        a, b = fix["fields"]
        cand = rec.candidate or {}
        va, vb = cand.get(a), cand.get(b)
        _patch(rec, a, vb)
        _patch(rec, b, va)
    elif action == "link_customer":
        cand = dict(rec.candidate or {})
        cand["_customer_override"] = fix["customer_id"]
        rec.candidate = cand
    elif action == "drop_record":
        _resolve(exc, "fixed", {"action": "drop_record", "by": by})
        _ignore_record(session, rec, "duplicate dropped", by)
        return exc
    _resolve(exc, "fixed", {"action": action, "by": by, "applied": fix})
    return exc


def edit_value(session: Session, exc: ExceptionRecord, field: str, value: Any, by: str = "reviewer") -> ExceptionRecord:
    if exc.status != "open":
        raise QueueError(f"Exception {exc.id} is already {exc.status}", 409)
    rec = session.get(StagedRecord, exc.staged_record_id)
    coerced = coerce_manual(exc.entity, field, value)
    _patch(rec, field, coerced)
    _resolve(exc, "fixed", {"action": "edit", "by": by, "field": field, "value": coerced})
    return exc


def ignore(session: Session, exc: ExceptionRecord, by: str = "reviewer", reason: str = "excluded by reviewer") -> ExceptionRecord:
    if exc.status != "open":
        raise QueueError(f"Exception {exc.id} is already {exc.status}", 409)
    if exc.severity == "warn":  # the record is already loaded; acknowledging the flag is enough
        _resolve(exc, "ignored", {"action": "acknowledge", "by": by, "reason": reason})
        return exc
    rec = session.get(StagedRecord, exc.staged_record_id)
    _ignore_record(session, rec, reason, by)
    return exc


def bulk_apply(session: Session, rule_id: str, run_id: str | None = None, by: str = "reviewer") -> dict[str, int]:
    q = session.query(ExceptionRecord).filter(ExceptionRecord.rule_id == rule_id, ExceptionRecord.status == "open")
    if run_id:
        q = q.filter(ExceptionRecord.run_id == run_id)
    applied = skipped = 0
    for exc in q.all():
        if exc.status == "open" and is_actionable(exc.suggested_fix):
            apply_fix(session, exc, by)
            applied += 1
        else:
            skipped += 1
    return {"applied": applied, "skipped": skipped}
