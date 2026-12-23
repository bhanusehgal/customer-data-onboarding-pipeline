"""Deterministic mapping proposer: header similarity + value-pattern evidence.

Runs offline with no model, so CI and air-gapped deployments always have a baseline.
It also suggests the transform for each mapped field from the column profile.
"""
from __future__ import annotations

from typing import Any

from rapidfuzz import fuzz

from app.catalog import EntityDef, FieldDef
from app.transforms.patterns import EU_DECIMAL_RE, normalize_header

ABBREVIATIONS = {
    "acct": "account", "acc": "account", "cust": "customer", "cid": "customer id", "addr": "address",
    "amt": "amount", "ccy": "currency", "cur": "currency", "curr": "currency", "dt": "date", "inv": "invoice",
    "no": "number", "num": "number", "nr": "number", "tkt": "ticket", "prio": "priority", "pri": "priority",
    "cat": "category", "ctry": "country", "cntry": "country", "cc": "country code", "tel": "telephone",
    "ph": "phone", "req": "requester", "crt": "created", "crtd": "created", "org": "organization", "nm": "name",
    "eml": "email", "sts": "status", "stat": "status", "ind": "industry", "opn": "opened", "cls": "closed",
    "iss": "issued", "pay": "payment", "ref": "reference", "qty": "quantity", "desc": "description",
    "id": "id", "e": "e", "mail": "mail", "own": "owner", "rmk": "remark",
}
ID_FIELDS = {"source_customer_id", "invoice_id", "ticket_id"}


def expand(name: str) -> str:
    tokens = normalize_header(name).split()
    return " ".join(ABBREVIATIONS.get(t, t) for t in tokens)


def _candidates(f: FieldDef) -> list[str]:
    return [normalize_header(f.name.replace("_", " "))] + [normalize_header(s) for s in f.synonyms]


def name_score(column: str, f: FieldDef) -> float:
    col = expand(column)
    raw = normalize_header(column)
    best = 0.0
    for cand in _candidates(f):
        if col == cand or raw == cand or col.replace(" ", "") == cand.replace(" ", ""):
            return 1.0
        s = 0.55 * fuzz.token_sort_ratio(col, cand) + 0.45 * fuzz.token_set_ratio(col, cand)
        best = max(best, s / 100)
    return best


def enum_match_share(profile: dict[str, Any], f: FieldDef) -> tuple[float, dict[str, str], list[str]]:
    """Share of rows whose value maps onto the enum via synonyms, the mapping, and unmatched values."""
    top = profile.get("top_values") or []
    if not top or not f.values:
        return 0.0, {}, []
    lookup: dict[str, str] = {}
    for canon in f.values:
        for syn in [canon, *f.value_synonyms.get(canon, [])]:
            lookup[syn.lower()] = canon
    total = sum(c for _, c in top) or 1
    matched, mapping, unmatched = 0, {}, []
    for value, count in top:
        key = str(value).strip().lower()
        canon = lookup.get(key)
        if canon is None:
            best = max(lookup, key=lambda s: fuzz.ratio(s, key))
            if fuzz.ratio(best, key) >= 88:
                canon = lookup[best]
        if canon:
            mapping[str(value)] = canon
            matched += count
        else:
            unmatched.append(str(value))
    return matched / total, mapping, unmatched


def type_score(profile: dict[str, Any], f: FieldDef) -> float:
    ts, pat, t = profile.get("type_scores", {}), profile.get("patterns", {}), f.type
    inferred = profile.get("inferred_type")
    if profile.get("null_pct", 0) >= 0.999:
        return 0.0
    if t == "email":
        return ts.get("email", 0)
    if t == "phone":
        return ts.get("phone", 0)
    if t == "datetime":
        return max(ts.get("datetime", 0), ts.get("epoch", 0))
    if t == "integer":
        if inferred in ("epoch", "datetime", "phone"):
            return 0.1
        return ts.get("decimal", 0) * 0.9
    if t == "currency":
        return max(pat.get("currency_code", 0), 0.6 if profile.get("max_len", 0) <= 8 and inferred == "string" else 0)
    if t == "country":
        return pat.get("country_like", 0)
    if t == "enum":
        share, _, _ = enum_match_share(profile, f)
        return share
    if t == "customer_ref":
        if f.name == "customer_ref":
            return max(ts.get("email", 0), pat.get("prefixed_id", 0), ts.get("integer", 0)) * 0.85
    if t == "string":
        if f.name in ID_FIELDS:
            uniq = pat.get("uniqueness", 0)
            idish = max(pat.get("prefixed_id", 0), ts.get("integer", 0))
            return 0.5 * uniq + 0.5 * idish
        if inferred in ("email", "epoch", "datetime", "phone", "integer", "decimal"):
            return 0.15
        return 0.55
    return 0.3


def suggest_transform(f: FieldDef, profile: dict[str, Any]) -> tuple[dict[str, Any], list[str], bool]:
    """Pick a transform + args for a target field given the column profile.
    Returns (spec, notes, ambiguous)."""
    notes: list[str] = []
    ts = profile.get("type_scores", {})
    t = f.type
    if t == "email":
        return {"name": "normalize_email", "args": {}}, notes, False
    if t == "phone":
        return {"name": "normalize_phone", "args": {"default_country_code": "1"}}, ["assumes +1 for 10-digit national numbers"], False
    if t == "country":
        return {"name": "country_to_iso2", "args": {}}, notes, False
    if t == "currency":
        return {"name": "currency_code", "args": {}}, notes, False
    if t == "customer_ref":
        if ts.get("email", 0) >= 0.8:
            return {"name": "normalize_email", "args": {}}, ["customer is referenced by email; resolved by identity matching"], False
        return {"name": "trim", "args": {}}, ["customer is referenced by an ID; resolved by identity matching"], False
    if t == "datetime":
        if ts.get("epoch", 0) >= 0.8:
            unit = "ms" if (profile.get("numeric", {}).get("max", 0) or 0) > 1e11 else "s"
            return {"name": "parse_epoch", "args": {"unit": unit}}, [f"values are Unix timestamps ({unit})"], False
        formats = profile.get("date_formats") or []
        if not formats:
            return {"name": "parse_date", "args": {"formats": ["iso"]}}, ["no date format detected"], True
        best = formats[0]
        ambiguous = False
        rivals = [x for x in formats[1:] if x["match"] >= best["match"] - 0.001 and x["format"] != "iso"
                  and set(x["format"].replace("/", "").replace(".", "").replace("-", "")) ==
                  set(best["format"].replace("/", "").replace(".", "").replace("-", ""))
                  and x["format"] != best["format"]]
        if rivals and best["format"] != "iso":
            ambiguous = True
            notes.append(f"day/month order is ambiguous: {best['format']} and {rivals[0]['format']} both parse every value")
        if best["match"] < 1.0:
            notes.append(f"{best['format']} parses {best['match']:.0%} of values; the rest go to the exception queue")
        return {"name": "parse_date", "args": {"formats": [best["format"]]}}, notes, ambiguous
    if t == "integer":
        samples = [str(s) for s in profile.get("samples", [])]
        if f.name.endswith("_cents"):
            if any("." in s or "," in s for s in samples) or profile.get("inferred_type") == "decimal":
                sep = "," if samples and sum(bool(EU_DECIMAL_RE.match(s)) for s in samples) > len(samples) / 2 else "."
                return {"name": "to_cents", "args": {"unit": "major", "decimal_separator": sep}}, \
                    ["values have decimals, so they are whole currency units; converting to cents"], False
            name = normalize_header(profile["name"])
            if any(tok in name.split() for tok in ("cents", "c", "minor")) or "cent" in name:
                return {"name": "to_cents", "args": {"unit": "minor"}}, ["column name says the values are already cents"], False
            return {"name": "to_cents", "args": {"unit": "minor"}}, \
                ["integer amounts: cannot tell cents from whole units by shape alone; check one invoice against its PDF"], True
        return {"name": "to_integer", "args": {}}, notes, False
    if t == "enum":
        share, mapping, unmatched = enum_match_share(profile, f)
        if unmatched:
            notes.append(f"unmapped values: {', '.join(unmatched[:6])}")
        return {"name": "map_enum", "args": {"mapping": mapping}}, notes, share < 0.9
    return {"name": "trim", "args": {}}, notes, False


def propose(profile: dict[str, Any], entity: EntityDef, threshold: float = 0.75) -> list[dict[str, Any]]:
    columns = profile["columns"]
    fields = list(entity.fields.values())
    scores: dict[tuple[str, str], tuple[float, float, float]] = {}
    for col in columns:
        for f in fields:
            ns, tys = name_score(col["name"], f), type_score(col, f)
            scores[(col["name"], f.name)] = (0.55 * ns + 0.45 * tys, ns, tys)

    # Greedy one-to-one assignment by descending combined score.
    assigned: dict[str, str] = {}
    used_targets: set[str] = set()
    for (c, fname), (s, _, _) in sorted(scores.items(), key=lambda kv: -kv[1][0]):
        if s < 0.42:
            break
        if c in assigned or fname in used_targets:
            continue
        assigned[c] = fname
        used_targets.add(fname)

    proposals = []
    for col in columns:
        c = col["name"]
        ranked = sorted(((fname, scores[(c, fname)]) for fname in entity.fields), key=lambda kv: -kv[1][0])
        target = assigned.get(c)
        alternatives = [{"target_field": fn, "score": round(sc[0], 3)} for fn, sc in ranked if fn != target][:3]
        if target is None:
            proposals.append({
                "source_column": c, "target_field": None, "transform": None, "confidence": round(1 - (ranked[0][1][0] if ranked else 0), 3),
                "needs_review": bool(ranked and ranked[0][1][0] >= 0.42),
                "rationale": "No canonical field fits well; left unmapped (data is kept in the raw record)."
                + (f" Closest: {ranked[0][0]} ({ranked[0][1][0]:.0%})." if ranked else ""),
                "alternatives": alternatives, "proposer": "heuristic", "notes": [], "status": "proposed",
            })
            continue
        combined, ns, tys = scores[(c, target)]
        f = entity.fields[target]
        spec, notes, ambiguous = suggest_transform(f, col)
        # Competition: another column that wanted this target, or another target this column fits.
        rival_cols = [(oc["name"], scores[(oc["name"], target)][0]) for oc in columns if oc["name"] != c]
        best_rival_col = max(rival_cols, key=lambda x: x[1]) if rival_cols else None
        second_target = next((sc[0] for fn, sc in ranked if fn != target), 0.0)
        reasons = []
        if best_rival_col and best_rival_col[1] >= combined - 0.08:
            reasons.append(f"'{best_rival_col[0]}' is a close competitor for {target} ({best_rival_col[1]:.0%})")
        if second_target >= combined - 0.08:
            reasons.append("another canonical field fits almost as well")
        if ambiguous:
            reasons.append("transform needs a decision")
        confidence = round(max(0.0, combined - (0.1 if reasons else 0.0)), 3)
        needs_review = confidence < threshold or bool(reasons)
        # transform notes are returned separately (shown as notes), not repeated in the rationale
        rationale = (f"Header '{c}' ~ '{target}' (name match {ns:.0%}); values fit type '{f.type}' ({tys:.0%})."
                     + (" Review: " + "; ".join(reasons) + "." if reasons else ""))
        proposals.append({
            "source_column": c, "target_field": target, "transform": spec, "confidence": confidence,
            "needs_review": needs_review, "rationale": rationale, "alternatives": alternatives,
            "proposer": "heuristic", "notes": notes, "status": "proposed",
        })
    return proposals
