"""Produce a mapping proposal in the configured mode (heuristic | llm | hybrid)."""
from __future__ import annotations

from typing import Any

import structlog
from sqlalchemy.orm import Session

from app.catalog import EntityDef
from app.config import get_settings
from app.mapping import heuristic
from app.mapping.llm import LlmMappingProposal, LlmUnavailable, cache_key, call_model, model_id
from app.mapping.merge import llm_fields, merge
from app.models import LlmCache

log = structlog.get_logger(__name__)


def propose_mapping(session: Session, source: str, entity: EntityDef, profile: dict[str, Any], fp_hash: str,
                    mode: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    settings = get_settings()
    mode = mode or settings.mapper_mode
    threshold = settings.review_confidence_threshold
    h_fields = heuristic.propose(profile, entity, threshold)
    meta: dict[str, Any] = {"requested_mode": mode, "mode": "heuristic"}
    if mode == "heuristic":
        return h_fields, meta

    key = cache_key(source, fp_hash, entity, model_id())
    cached = session.get(LlmCache, key)
    try:
        if cached:
            proposal = LlmMappingProposal.model_validate(cached.response)
            meta["llm"] = {**cached.usage, "cached": True}
        else:
            proposal, usage = call_model(source, profile, entity)
            session.add(LlmCache(key=key, response=proposal.model_dump(), usage=usage))
            meta["llm"] = {**usage, "cached": False}
    except LlmUnavailable as exc:
        log.warning("llm_unavailable_fallback", source=source, reason=str(exc))
        meta.update(mode="heuristic", fallback_reason=str(exc))
        return h_fields, meta

    meta["questions_for_customer"] = proposal.questions_for_customer
    m_fields = llm_fields(proposal, profile, entity, threshold)
    if mode == "llm":
        meta["mode"] = "llm"
        out = []
        for h in h_fields:
            out.append(m_fields.get(h["source_column"]) or {**h, "needs_review": True,
                                                            "notes": h["notes"] + ["model returned no proposal"]})
        return out, meta
    meta["mode"] = "hybrid"
    return merge(h_fields, m_fields, threshold), meta
