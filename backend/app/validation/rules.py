"""Deterministic validation rules. Each returns Issues with a reason and, when one can
be computed safely, a suggested fix (never applied automatically)."""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.catalog import BusinessRuleDef, EntityDef, FieldDef
from app.transforms.patterns import (
    COUNTRY_ALIASES,
    CURRENCY_ALIASES,
    EMAIL_RE,
    ISO_COUNTRIES,
    ISO_CURRENCIES,
)
from app.validation.expressions import ExpressionError, compile_expr, evaluate
from app.validation.issues import Issue

E164_RE = re.compile(r"^\+\d{8,15}$")


def parse_iso(v: Any) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def typed_view(candidate: dict[str, Any], entity: EntityDef) -> dict[str, Any]:
    """Candidate values with datetimes as datetime objects, for rule evaluation."""
    out = {}
    for name, f in entity.fields.items():
        v = candidate.get(name)
        out[name] = parse_iso(v) if f.type == "datetime" and v is not None else v
    return out


# ------------------------------------------------------------- required
def check_required(candidate: dict[str, Any], entity: EntityDef, skip: set[str]) -> list[Issue]:
    issues = []
    for name in entity.required_fields:
        if name in skip:
            continue
        v = candidate.get(name)
        if v is None or (isinstance(v, str) and not v.strip()):
            issues.append(Issue("REQUIRED_MISSING", "error", name, f"Required field '{name}' is empty",
                                {"action": "manual", "note": "Request the value from the source system or enter it."}))
    return issues


# ------------------------------------------------------------- types
def _email_fix(v: str) -> dict[str, Any] | None:
    candidate = re.sub(r"\s+at\s+", "@", v.strip(), flags=re.I).replace(" ", "").lower()
    if candidate != v and EMAIL_RE.match(candidate):
        return {"action": "set", "field": None, "value": candidate, "confidence": "high", "note": f"looks like '{candidate}'"}
    return None


def check_type(name: str, f: FieldDef, v: Any) -> Issue | None:
    if v is None:
        return None
    t = f.type
    bad: str | None = None
    fix: dict[str, Any] | None = None
    if t == "email":
        if not (isinstance(v, str) and EMAIL_RE.match(v)):
            bad, fix = f"'{v}' is not a valid email address", _email_fix(str(v))
    elif t == "phone":
        if not (isinstance(v, str) and E164_RE.match(v)):
            bad = f"'{v}' is not an E.164 phone number"
    elif t == "country":
        if not (isinstance(v, str) and v in ISO_COUNTRIES):
            bad = f"'{v}' is not an ISO 3166 alpha-2 country code"
            hit = COUNTRY_ALIASES.get(str(v).strip().lower())
            fix = {"action": "set", "field": None, "value": hit, "confidence": "high", "note": f"'{v}' = {hit}"} if hit else None
    elif t == "currency":
        if not (isinstance(v, str) and v in ISO_CURRENCIES):
            bad = f"'{v}' is not an ISO 4217 currency code"
            hit = CURRENCY_ALIASES.get(str(v).strip().upper())
            fix = ({"action": "set", "field": None, "value": hit, "confidence": "medium",
                    "note": f"'{v}' usually means {hit}; confirm against the invoice"} if hit else None)
    elif t == "datetime":
        if parse_iso(v) is None:
            bad = f"'{v}' is not a valid timestamp"
    elif t == "integer":
        if not isinstance(v, int) or isinstance(v, bool):
            bad = f"'{v}' is not an integer"
    elif t == "enum":
        if v not in (f.values or []):
            bad = f"'{v}' is not one of {f.values}"
    elif t in ("string", "customer_ref"):
        if not isinstance(v, (str, int)):
            bad = f"'{v}' is not text"
    if bad is None:
        return None
    if fix is not None:
        fix["field"] = name
    return Issue("TYPE_INVALID", "error", name, bad, fix)


def check_types(candidate: dict[str, Any], entity: EntityDef, skip: set[str]) -> list[Issue]:
    issues = []
    for name, f in entity.fields.items():
        if name in skip:
            continue
        issue = check_type(name, f, candidate.get(name))
        if issue:
            issues.append(issue)
    return issues


# ------------------------------------------------------------- duplicates
def natural_key(candidate: dict[str, Any], entity: EntityDef) -> str | None:
    parts = [candidate.get(k) for k in entity.natural_key]
    if any(p is None or str(p).strip() == "" for p in parts):
        return None
    return "|".join(str(p).strip() for p in parts)


def check_duplicate(candidate: dict[str, Any], first: dict[str, Any] | None, first_row: int | None, key: str) -> Issue | None:
    if first is None:
        return None
    if {k: v for k, v in candidate.items() if not k.startswith("_")} == {k: v for k, v in first.items() if not k.startswith("_")}:
        return Issue("DUPLICATE_EXACT", "error", None, f"Exact duplicate of row {first_row} (key {key})",
                     {"action": "drop_record", "confidence": "high", "note": "Drop this copy; the first occurrence is kept."})
    diffs = [k for k in candidate if not k.startswith("_") and candidate.get(k) != first.get(k)]
    return Issue("DUPLICATE_CONFLICT", "error", None,
                 f"Key {key} already used by row {first_row} with different values in: {', '.join(diffs)}",
                 {"action": "manual", "note": "Decide which version is current; ignore the other."},
                 {"conflicting_fields": diffs, "first_row": first_row})


# ------------------------------------------------------------- business
class CompiledRule:
    def __init__(self, rule: BusinessRuleDef):
        self.rule = rule
        self.when = compile_expr(rule.when) if rule.when else None
        self.check = compile_expr(rule.check)


def compile_rules(rules: list[BusinessRuleDef]) -> dict[str, list[CompiledRule]]:
    out: dict[str, list[CompiledRule]] = {}
    for r in rules:
        out.setdefault(r.entity, []).append(CompiledRule(r))
    return out


def check_business(candidate: dict[str, Any], entity: EntityDef, rules: list[CompiledRule],
                   funcs: dict[str, Callable[..., Any]]) -> list[Issue]:
    names = typed_view(candidate, entity)
    issues = []
    for cr in rules:
        r = cr.rule
        try:
            if cr.when is not None and not evaluate(cr.when, names, funcs):
                continue
            ok = evaluate(cr.check, names, funcs)
        except (TypeError, ExpressionError):
            continue  # a value of the wrong type is reported by the type rule
        if ok:
            continue
        fix = None
        if r.fix:
            if r.fix.swap:
                a, b = r.fix.swap
                fix = {"action": "swap", "fields": [a, b], "confidence": "medium", "note": r.fix.note}
            elif r.fix.set:
                fix = {"action": "set_many", "values": r.fix.set, "confidence": "medium", "note": r.fix.note}
            else:
                fix = {"action": "manual", "note": r.fix.note}
        fields_in_check = [n for n in entity.fields if n in r.check]
        issues.append(Issue(r.id, r.severity, fields_in_check[0] if fields_in_check else None, r.description, fix))
    return issues
