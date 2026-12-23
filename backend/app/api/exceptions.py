from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.serializers import exception_out
from app.db import get_db
from app.exceptions import queue
from app.models import ExceptionRecord, StagedRecord
from app.pipeline import orchestrator

router = APIRouter(prefix="/exceptions", tags=["exception queue"])


def _exc(db: Session, exc_id: int) -> ExceptionRecord:
    e = db.get(ExceptionRecord, exc_id)
    if e is None:
        raise HTTPException(404, f"Exception {exc_id} not found")
    return e


@router.get("")
def list_exceptions(run_id: str | None = None, source: str | None = None, status: str | None = "open",
                    rule_id: str | None = None, severity: str | None = None, limit: int = Query(200, le=2000),
                    offset: int = 0, db: Session = Depends(get_db)):
    q = select(ExceptionRecord)
    for col, val in ((ExceptionRecord.run_id, run_id), (ExceptionRecord.source, source),
                     (ExceptionRecord.status, status), (ExceptionRecord.rule_id, rule_id),
                     (ExceptionRecord.severity, severity)):
        if val:
            q = q.where(col == val)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(ExceptionRecord.source, ExceptionRecord.id).offset(offset).limit(limit)).all()
    return {"total": total, "items": [exception_out(e) for e in rows]}


@router.get("/summary")
def summary(db: Session = Depends(get_db)):
    rows = db.execute(select(ExceptionRecord.source, ExceptionRecord.rule_id, ExceptionRecord.severity,
                             ExceptionRecord.status, func.count())
                      .group_by(ExceptionRecord.source, ExceptionRecord.rule_id, ExceptionRecord.severity,
                                ExceptionRecord.status)).all()
    return [{"source": s, "rule_id": r, "severity": sev, "status": st, "count": c} for s, r, sev, st, c in rows]


@router.get("/{exc_id}")
def get_exception(exc_id: int, db: Session = Depends(get_db)):
    e = _exc(db, exc_id)
    rec = db.get(StagedRecord, e.staged_record_id)
    return {**exception_out(e), "record": {"row_number": rec.row_number, "status": rec.status, "raw": rec.raw,
                                           "candidate": rec.candidate}}


class ActorIn(BaseModel):
    by: str = "reviewer"


@router.post("/{exc_id}/apply-fix", summary="Apply the suggested fix (re-validated on reprocess)")
def apply_fix(exc_id: int, body: ActorIn | None = None, db: Session = Depends(get_db)):
    e = queue.apply_fix(db, _exc(db, exc_id), (body or ActorIn()).by)
    db.commit()
    return exception_out(e)


class EditIn(BaseModel):
    field: str
    value: Any
    by: str = "reviewer"


@router.post("/{exc_id}/edit", summary="Set a field value by hand")
def edit(exc_id: int, body: EditIn, db: Session = Depends(get_db)):
    e = queue.edit_value(db, _exc(db, exc_id), body.field, body.value, body.by)
    db.commit()
    return exception_out(e)


class IgnoreIn(BaseModel):
    by: str = "reviewer"
    reason: str = "excluded by reviewer"


@router.post("/{exc_id}/ignore", summary="Exclude the record (or acknowledge a warning)")
def ignore(exc_id: int, body: IgnoreIn | None = None, db: Session = Depends(get_db)):
    b = body or IgnoreIn()
    e = queue.ignore(db, _exc(db, exc_id), b.by, b.reason)
    db.commit()
    return exception_out(e)


class BulkIn(BaseModel):
    rule_id: str
    run_id: str | None = None
    by: str = "reviewer"


@router.post("/bulk-apply", summary="Apply every available suggested fix for one rule")
def bulk_apply(body: BulkIn, db: Session = Depends(get_db)):
    result = queue.bulk_apply(db, body.rule_id, body.run_id, body.by)
    db.commit()
    return result


class ReprocessIn(BaseModel):
    run_id: str | None = None
    source: str | None = None


@router.post("/reprocess", summary="Re-validate quarantined records")
def reprocess(body: ReprocessIn | None = None, db: Session = Depends(get_db)):
    b = body or ReprocessIn()
    result = orchestrator.reprocess(db, b.run_id, b.source)
    db.commit()
    return result
