"""Source schema drift: compare a new delivery's fingerprint with the fingerprint the
approved mapping was built on, and explain which canonical fields it breaks."""
from __future__ import annotations

from typing import Any

from rapidfuzz import fuzz

from app.catalog import EntityDef
from app.transforms.patterns import normalize_header

COMPATIBLE_TYPES = {
    frozenset({"integer", "decimal"}), frozenset({"phone", "integer"}), frozenset({"string", "phone"}),
}


def _compatible(a: str, b: str) -> bool:
    return a == b or frozenset({a, b}) in COMPATIBLE_TYPES or "empty" in (a, b)


def detect_drift(old_fp: list[list[str]], new_fp: list[list[str]], mapping_fields: list[dict[str, Any]],
                 entity: EntityDef, new_profile: dict[str, Any] | None = None) -> dict[str, Any]:
    old = {c[0]: c for c in old_fp}
    new = {c[0]: c for c in new_fp}
    removed = [c for c in old if c not in new]
    added = [c for c in new if c not in old]
    type_changed = [
        {"column": c, "from": old[c][1], "to": new[c][1]}
        for c in old if c in new and not _compatible(old[c][1], new[c][1])
    ]

    # Likely renames: removed column whose name (and type) closely matches an added one.
    renamed: list[dict[str, Any]] = []
    taken: set[str] = set()
    for r in removed:
        best, best_score = None, 0.0
        for a in added:
            if a in taken:
                continue
            score = fuzz.token_set_ratio(normalize_header(r), normalize_header(a))
            score = max(score, fuzz.ratio(normalize_header(r).replace(" ", ""), normalize_header(a).replace(" ", "")))
            if _compatible(old[r][1], new[a][1]):
                score += 10
            if score > best_score:
                best, best_score = a, score
        if best is not None and best_score >= 70:
            renamed.append({"from": r, "to": best, "score": round(min(best_score, 100) / 100, 2)})
            taken.add(best)
    renamed_from = {x["from"]: x["to"] for x in renamed}

    impacted: list[dict[str, Any]] = []
    for f in mapping_fields:
        col, target = f.get("source_column"), f.get("target_field")
        if not target or f.get("status") == "rejected":
            continue
        required = entity.fields[target].required if target in entity.fields else False
        if col in renamed_from:
            impacted.append({"target_field": target, "source_column": col, "change": "renamed",
                             "detail": f"'{col}' now appears as '{renamed_from[col]}'", "required": required,
                             "suggestion": {"source_column": renamed_from[col]}})
        elif col in removed:
            impacted.append({"target_field": target, "source_column": col, "change": "removed",
                             "detail": f"'{col}' is no longer delivered", "required": required, "suggestion": None})
        else:
            tc = next((t for t in type_changed if t["column"] == col), None)
            if tc:
                impacted.append({"target_field": target, "source_column": col, "change": "type_changed",
                                 "detail": f"'{col}' changed from {tc['from']} to {tc['to']}; the approved transform "
                                           f"'{(f.get('transform') or {}).get('name')}' will likely fail",
                                 "required": required, "suggestion": None})

    blocking = any(i["required"] for i in impacted)
    detected = bool(removed or added or type_changed)
    parts = []
    if renamed:
        parts.append(f"{len(renamed)} renamed")
    if removed:
        parts.append(f"{len(removed) - len(renamed)} removed" if len(removed) > len(renamed) else "")
    if added:
        parts.append(f"{len(added) - len(renamed)} added" if len(added) > len(renamed) else "")
    if type_changed:
        parts.append(f"{len(type_changed)} type changes")
    summary = ", ".join(p for p in parts if p) or "no schema changes"
    if impacted:
        summary += f"; {len(impacted)} mapped field(s) affected" + (" (blocking: required fields)" if blocking else "")
    return {
        "detected": detected,
        "blocking": blocking,
        "summary": summary,
        "added": [a for a in added if a not in taken],
        "removed": [r for r in removed if r not in renamed_from],
        "renamed": renamed,
        "type_changed": type_changed,
        "impacted_fields": impacted,
    }
