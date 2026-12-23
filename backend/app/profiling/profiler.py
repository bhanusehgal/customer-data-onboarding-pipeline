"""Column profiling: inferred types, null rates, cardinality, value patterns, samples.
The profile drives the heuristic mapper, the LLM prompt (masked), and drift detection."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Any

from app.transforms.patterns import (
    COUNTRY_ALIASES,
    CURRENCY_RE,
    EMAIL_RE,
    INT_RE,
    ISO_COUNTRIES,
    ISO_CURRENCIES,
    PREFIXED_ID_RE,
    as_text,
    date_format_scores,
    is_epoch,
    is_null,
    looks_like_decimal,
    looks_like_phone,
)

TYPE_PRIORITY = ["email", "epoch", "datetime", "phone", "integer", "decimal", "boolean", "string"]
BOOL_VALUES = {"true", "false", "yes", "no", "y", "n", "0", "1"}


def _type_scores(vals: list[Any]) -> tuple[dict[str, float], list[dict[str, Any]]]:
    n = len(vals)
    if n == 0:
        return {}, []
    texts = [as_text(v).strip() for v in vals]
    date_scores = date_format_scores(vals)
    scores = {
        "email": sum(bool(EMAIL_RE.match(t)) for t in texts) / n,
        "epoch": sum(is_epoch(v) is not None for v in vals) / n,
        "datetime": date_scores[0]["match"] if date_scores else 0.0,
        "phone": sum(looks_like_phone(t) for t in texts) / n,
        "integer": sum((isinstance(v, int) and not isinstance(v, bool)) or bool(INT_RE.match(t)) for v, t in zip(vals, texts, strict=False)) / n,
        "decimal": sum(looks_like_decimal(v) for v in vals) / n,
        "boolean": sum(isinstance(v, bool) or t.lower() in BOOL_VALUES for v, t in zip(vals, texts, strict=False)) / n,
        "string": 1.0,
    }
    # an all-integer column of 1s and 0s is boolean-ish, but integers come first
    return {k: round(v, 4) for k, v in scores.items()}, date_scores


def infer_type(scores: dict[str, float], threshold: float = 0.8) -> str:
    if not scores:
        return "empty"
    for t in TYPE_PRIORITY:
        if scores.get(t, 0) >= threshold:
            if t == "boolean" and scores.get("integer", 0) >= threshold:
                continue
            return t
    return "string"


def profile_column(name: str, values: list[Any]) -> dict[str, Any]:
    total = len(values)
    non_null = [v for v in values if not is_null(v)]
    nn = len(non_null)
    texts = [as_text(v).strip() for v in non_null]
    counts = Counter(texts)
    scores, date_scores = _type_scores(non_null)
    inferred = infer_type(scores)
    prof: dict[str, Any] = {
        "name": name,
        "inferred_type": inferred,
        "type_scores": scores,
        "null_count": total - nn,
        "null_pct": round((total - nn) / total, 4) if total else 1.0,
        "distinct_count": len(counts),
        "samples": list(dict.fromkeys(texts))[:6],
        "top_values": [[v, c] for v, c in counts.most_common(12)] if len(counts) <= 25 else [],
        "min_len": min((len(t) for t in texts), default=0),
        "max_len": max((len(t) for t in texts), default=0),
        "date_formats": date_scores[:4],
        "patterns": {
            "prefixed_id": round(sum(bool(PREFIXED_ID_RE.match(t)) for t in texts) / nn, 4) if nn else 0,
            "currency_code": round(sum(bool(CURRENCY_RE.match(t)) and t.upper() in ISO_CURRENCIES for t in texts) / nn, 4) if nn else 0,
            "country_like": round(sum(t.lower() in COUNTRY_ALIASES or t.upper() in ISO_COUNTRIES for t in texts) / nn, 4) if nn else 0,
            "has_thousands_sep": round(sum("," in t and "." in t for t in texts) / nn, 4) if nn else 0,
            "uniqueness": round(len(counts) / nn, 4) if nn else 0,
        },
    }
    if inferred in ("integer", "decimal", "epoch"):
        nums = []
        for t in texts:
            try:
                nums.append(float(t.replace(",", "")))
            except ValueError:
                pass
        if nums:
            prof["numeric"] = {"min": min(nums), "max": max(nums), "mean": round(sum(nums) / len(nums), 2)}
    return prof


def profile_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    columns: list[str] = []
    for r in records:
        for k in r:
            if k not in columns:
                columns.append(k)
    profiles = [profile_column(c, [r.get(c) for r in records]) for c in columns]
    return {"record_count": len(records), "column_count": len(columns), "columns": profiles}


def null_band(null_pct: float) -> str:
    if null_pct >= 0.999:
        return "empty"
    if null_pct >= 0.5:
        return "sparse"
    return "dense"


def fingerprint(profile: dict[str, Any]) -> list[list[str]]:
    """A schema fingerprint: (column, inferred type, null band), sorted by column."""
    return sorted([c["name"], c["inferred_type"], null_band(c["null_pct"])] for c in profile["columns"])


def fingerprint_hash(fp: list[list[str]]) -> str:
    return hashlib.sha256(json.dumps(fp, sort_keys=True).encode()).hexdigest()
