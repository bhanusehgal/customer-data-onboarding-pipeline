from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.serializers import alert_out, canonical_out, run_out
from app.catalog import load_canonical_schema
from app.config import REPO_DIR
from app.db import get_db
from app.models import Alert, CanonicalRecord, Run

router = APIRouter(tags=["data & ops"])


@router.get("/drift/{source}", summary="Latest drift report for a source, plus history")
def drift(source: str, db: Session = Depends(get_db)):
    runs = db.scalars(select(Run).where(Run.source == source).order_by(Run.created_at.desc()).limit(20)).all()
    if not runs:
        raise HTTPException(404, f"No runs for '{source}'")
    return {"source": source, "latest": run_out(runs[0])["drift"], "latest_run_id": runs[0].id,
            "history": [{"run_id": r.id, "created_at": r.created_at.isoformat(), "fingerprint_hash": r.fingerprint_hash[:12],
                         "drift_detected": bool(r.drift and r.drift.get("detected")),
                         "blocking": bool(r.drift and r.drift.get("blocking")), "summary": (r.drift or {}).get("summary")}
                        for r in runs]}


@router.get("/canonical/{entity}", summary="Loaded canonical records")
def canonical(entity: str, limit: int = Query(100, le=2000), offset: int = 0, db: Session = Depends(get_db)):
    if entity not in load_canonical_schema().entities:
        raise HTTPException(404, f"Unknown entity '{entity}'")
    total = db.scalar(select(func.count()).select_from(CanonicalRecord).where(CanonicalRecord.entity == entity))
    rows = db.scalars(select(CanonicalRecord).where(CanonicalRecord.entity == entity)
                      .order_by(CanonicalRecord.natural_key).offset(offset).limit(limit)).all()
    return {"total": total, "items": [canonical_out(r) for r in rows]}


@router.get("/stats", summary="Counts per entity")
def stats(db: Session = Depends(get_db)):
    rows = db.execute(select(CanonicalRecord.entity, func.count()).group_by(CanonicalRecord.entity)).all()
    return {e: c for e, c in rows}


@router.get("/alerts")
def alerts(limit: int = Query(50, le=500), db: Session = Depends(get_db)):
    return [alert_out(a) for a in db.scalars(select(Alert).order_by(Alert.id.desc()).limit(limit))]


@router.get("/eval/latest", summary="Latest evaluation report")
def eval_latest():
    path = REPO_DIR / "eval" / "reports" / "latest.json"
    if not path.exists():
        raise HTTPException(404, "No evaluation report yet; run `python eval/run_eval.py`")
    return json.loads(path.read_text(encoding="utf-8"))
