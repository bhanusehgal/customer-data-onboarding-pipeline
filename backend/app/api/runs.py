from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.serializers import run_out, spec_out
from app.db import get_db
from app.models import Run, StagedRecord
from app.pipeline import orchestrator

router = APIRouter(prefix="/runs", tags=["runs"])


def _run(db: Session, run_id: str) -> Run:
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(404, f"Run {run_id} not found")
    return run


@router.get("")
def list_runs(source: str | None = None, limit: int = Query(50, le=500), db: Session = Depends(get_db)):
    q = select(Run).order_by(Run.created_at.desc()).limit(limit)
    if source:
        q = q.where(Run.source == source)
    return [run_out(r) for r in db.scalars(q)]


@router.get("/{run_id}")
def get_run(run_id: str, db: Session = Depends(get_db)):
    return run_out(_run(db, run_id))


@router.get("/{run_id}/profile")
def get_profile(run_id: str, db: Session = Depends(get_db)):
    run = _run(db, run_id)
    return {"run_id": run.id, "source": run.source, "fingerprint": run.fingerprint, **run.profile}


@router.get("/{run_id}/records")
def get_records(run_id: str, status: str | None = None, limit: int = Query(100, le=1000), offset: int = 0,
                db: Session = Depends(get_db)):
    _run(db, run_id)
    q = select(StagedRecord).where(StagedRecord.run_id == run_id)
    if status:
        q = q.where(StagedRecord.status == status)
    rows = db.scalars(q.order_by(StagedRecord.row_number).offset(offset).limit(limit)).all()
    return [{"id": r.id, "row_number": r.row_number, "status": r.status, "natural_key": r.natural_key,
             "customer_id": r.customer_id, "raw": r.raw, "candidate": r.candidate} for r in rows]


class ProposeIn(BaseModel):
    mode: Literal["heuristic", "llm", "hybrid"] | None = None


@router.post("/{run_id}/propose", status_code=201, summary="Propose a mapping (creates a draft version)")
def propose(run_id: str, body: ProposeIn | None = None, db: Session = Depends(get_db)):
    run = _run(db, run_id)
    spec = orchestrator.propose(db, run, body.mode if body else None)
    db.commit()
    return spec_out(spec)


class ExecuteIn(BaseModel):
    mapping_id: str | None = None


@router.post("/{run_id}/execute", summary="Run validation + load with an approved mapping")
def execute(run_id: str, body: ExecuteIn | None = None, db: Session = Depends(get_db)):
    run = _run(db, run_id)
    result = orchestrator.execute(db, run, body.mapping_id if body else None)
    db.commit()
    return result
