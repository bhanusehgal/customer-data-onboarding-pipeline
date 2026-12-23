from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.serializers import run_out
from app.catalog import load_sources
from app.db import get_db
from app.mapping.registry import latest_approved
from app.models import Run
from app.pipeline import orchestrator

router = APIRouter(prefix="/sources", tags=["sources"])

MAX_UPLOAD_BYTES = 50 * 1024 * 1024


@router.get("", summary="List configured sources with their latest run and approved mapping")
def list_sources(db: Session = Depends(get_db)):
    out = []
    for s in load_sources().values():
        last = db.scalars(select(Run).where(Run.source == s.name).order_by(Run.created_at.desc())).first()
        spec = latest_approved(db, s.name)
        out.append({"name": s.name, "display_name": s.display_name, "entity": s.entity, "connector": s.connector.type,
                    "load_order": s.load_order, "latest_run": run_out(last) if last else None,
                    "approved_mapping": {"id": spec.id, "version": spec.version} if spec else None})
    return out


@router.post("/{source}/uploads", summary="Upload a source file (CSV, XLSX, JSON)", status_code=201)
async def upload(source: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    if source not in load_sources():
        raise HTTPException(404, f"Unknown source '{source}'")
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File too large for the sample environment (50 MB)")
    run, dedup = orchestrator.ingest_upload(db, source, file.filename or "upload", content)
    db.commit()
    return JSONResponse(status_code=200 if dedup else 201, content={**run_out(run), "deduplicated": dedup})


@router.post("/{source}/pull", summary="Pull records from the source's REST API", status_code=201)
def pull(source: str, request: Request, db: Session = Depends(get_db)):
    if source not in load_sources():
        raise HTTPException(404, f"Unknown source '{source}'")
    run, dedup = orchestrator.ingest_pull(db, source, orchestrator.http_client_factory(request.app))
    db.commit()
    return JSONResponse(status_code=200 if dedup else 201, content={**run_out(run), "deduplicated": dedup})
