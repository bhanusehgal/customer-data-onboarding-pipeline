"""Turn a validated model proposal into mapping fields, and merge it with the heuristic.

Rules: the model's output is checked against the schema and the transform whitelist;
anything invalid falls back to the heuristic suggestion and is flagged. When the two
proposers disagree, the field is always flagged for review."""
from __future__ import annotations

import json
from typing import Any

from app.catalog import EntityDef
from app.mapping.heuristic import suggest_transform
from app.mapping.llm import LlmMappingProposal
from app.transforms.library import TransformSpecError, validate_spec


def llm_fields(proposal: LlmMappingProposal, profile: dict[str, Any], entity: EntityDef,
               threshold: float) -> dict[str, dict[str, Any]]:
    cols = {c["name"]: c for c in profile["columns"]}
    out: dict[str, dict[str, Any]] = {}
    for m in proposal.mappings:
        if m.source_column not in cols or m.source_column in out:
            continue
        notes: list[str] = []
        target = m.target_field if m.target_field in entity.fields else None
        if m.target_field and target is None:
            notes.append(f"model proposed unknown field '{m.target_field}'")
        spec = None
        if target:
            try:
                args = json.loads(m.transform_args_json or "{}")
                spec = validate_spec({"name": m.transform_name, "args": args if isinstance(args, dict) else {}})
            except (json.JSONDecodeError, TransformSpecError) as exc:
                spec, h_notes, _ = suggest_transform(entity.fields[target], cols[m.source_column])
                notes.append(f"model's transform rejected ({exc}); using rule-based transform")
        conf = max(0.0, min(1.0, float(m.confidence)))
        out[m.source_column] = {
            "source_column": m.source_column, "target_field": target, "transform": spec,
            "confidence": round(conf, 3), "needs_review": conf < threshold or bool(notes),
            "rationale": m.rationale, "alternatives": [{"target_field": a} for a in m.alternatives if a in entity.fields],
            "proposer": "llm", "notes": notes, "status": "proposed",
        }
    # one column per target: keep the most confident, flag the rest
    by_target: dict[str, list[dict[str, Any]]] = {}
    for f in out.values():
        if f["target_field"]:
            by_target.setdefault(f["target_field"], []).append(f)
    for target, fs in by_target.items():
        if len(fs) > 1:
            fs.sort(key=lambda f: -f["confidence"])
            for loser in fs[1:]:
                loser["notes"].append(f"also proposed for {target}; '{fs[0]['source_column']}' kept")
                loser["alternatives"].insert(0, {"target_field": target})
                loser["target_field"], loser["transform"], loser["needs_review"] = None, None, True
    return out


def merge(heuristic: list[dict[str, Any]], llm: dict[str, dict[str, Any]], threshold: float) -> list[dict[str, Any]]:
    merged = []
    for h in heuristic:
        col = h["source_column"]
        m = llm.get(col)
        if m is None:
            merged.append({**h, "proposer": "heuristic", "needs_review": True,
                           "notes": h["notes"] + ["model returned no proposal for this column"]})
            continue
        if m["target_field"] == h["target_field"]:
            conf = min(1.0, max(m["confidence"], h["confidence"]) + 0.05)
            transform, notes = m["transform"], list(m["notes"])
            review = conf < threshold or bool(m["notes"])
            if (m["transform"] or {}) != (h["transform"] or {}) and m["target_field"]:
                notes.append(f"rule-based transform would be {h['transform']}")
                review = review or h["needs_review"] or m["needs_review"]
            merged.append({
                **m, "transform": transform, "confidence": round(conf, 3), "needs_review": review,
                "rationale": m["rationale"] + (" Rule-based check agrees." if m["target_field"] else ""),
                "proposer": "hybrid", "notes": notes,
            })
        else:
            alts = [{"target_field": h["target_field"]}] if h["target_field"] else []
            merged.append({
                **m, "confidence": round(min(m["confidence"], 0.7), 3), "needs_review": True,
                "alternatives": alts + [a for a in m["alternatives"] if a.get("target_field") != h["target_field"]],
                "rationale": f"{m['rationale']} Rule-based matching suggested "
                             f"{h['target_field'] or 'leaving it unmapped'} instead, so this needs a decision.",
                "proposer": "hybrid", "notes": m["notes"] + ["model and rule-based proposals disagree"],
            })
    return merged
