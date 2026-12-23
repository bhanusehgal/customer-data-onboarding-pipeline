from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.serializers import spec_out
from app.catalog import load_canonical_schema
from app.db import get_db
from app.mapping import registry
from app.models import MappingSpec
from app.transforms.library import catalog

router = APIRouter(tags=["mappings"])


def _spec(db: Session, spec_id: str) -> MappingSpec:
    spec = db.get(MappingSpec, spec_id)
    if spec is None:
        raise HTTPException(404, f"Mapping {spec_id} not found")
    return spec


@router.get("/schema", summary="Canonical schema")
def schema():
    return load_canonical_schema().model_dump()


@router.get("/transforms", summary="Approved transform library")
def transforms():
    return catalog()


@router.get("/mappings")
def list_mappings(source: str | None = None, db: Session = Depends(get_db)):
    q = select(MappingSpec).order_by(MappingSpec.source, MappingSpec.version.desc())
    if source:
        q = q.where(MappingSpec.source == source)
    return [spec_out(s) for s in db.scalars(q)]


@router.get("/mappings/{spec_id}")
def get_mapping(spec_id: str, db: Session = Depends(get_db)):
    return spec_out(_spec(db, spec_id))


class FieldUpdate(BaseModel):
    source_column: str
    status: str | None = None
    target_field: str | None = None
    transform: dict[str, Any] | None = None
    model_config = {"extra": "forbid"}


class PatchIn(BaseModel):
    fields: list[FieldUpdate]


@router.patch("/mappings/{spec_id}", summary="Record reviewer decisions on a draft")
def patch_mapping(spec_id: str, body: PatchIn, db: Session = Depends(get_db)):
    spec = _spec(db, spec_id)
    updates = [u.model_dump(exclude_unset=True) for u in body.fields]
    registry.update_draft(db, spec, updates)
    db.commit()
    return spec_out(spec)


class ApproveIn(BaseModel):
    approved_by: str
    force: bool = False


@router.post("/mappings/{spec_id}/approve", summary="Approve a draft (it becomes immutable)")
def approve(spec_id: str, body: ApproveIn, db: Session = Depends(get_db)):
    spec = registry.approve(db, _spec(db, spec_id), body.approved_by, body.force)
    db.commit()
    return spec_out(spec)


@router.post("/mappings/{spec_id}/reject", summary="Discard a draft")
def reject(spec_id: str, db: Session = Depends(get_db)):
    spec = _spec(db, spec_id)
    if spec.status != "draft":
        raise HTTPException(409, f"Only drafts can be rejected (this one is {spec.status})")
    spec.status = "rejected"
    db.commit()
    return spec_out(spec)


@router.get("/mappings/{spec_id}/diff", summary="Diff against another version (default: the parent)")
def diff(spec_id: str, against: str | None = None, db: Session = Depends(get_db)):
    spec = _spec(db, spec_id)
    other_id = against or spec.parent_id
    other = _spec(db, other_id) if other_id else None
    return registry.diff(other, spec)
