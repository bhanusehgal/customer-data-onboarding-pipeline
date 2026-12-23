"""The whitelist of deterministic transforms a mapping may reference.

A mapping (whether proposed by the heuristic, the model, or a human) can only name a
transform from this registry and supply arguments that validate against its schema.
Nothing else executes. Transforms never guess: when a value can't be converted they
raise TransformError, optionally carrying a *suggested* fix that a human can accept
from the exception queue.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from rapidfuzz import fuzz, process

from app.transforms.patterns import (
    COUNTRY_ALIASES,
    DATE_FORMATS,
    ISO_COUNTRIES,
    as_text,
    is_null,
    try_parse_date,
)


class TransformError(Exception):
    def __init__(self, message: str, suggestion: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.suggestion = suggestion  # {"value": ..., "note": "..."}


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class TransformDef:
    name: str
    description: str
    args_model: type[BaseModel]
    fn: Callable[..., Any]
    target_types: tuple[str, ...]


REGISTRY: dict[str, TransformDef] = {}


def transform(name: str, description: str, args_model: type[BaseModel] = NoArgs, target_types: tuple[str, ...] = ()):
    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        REGISTRY[name] = TransformDef(name, description, args_model, fn, target_types)
        return fn

    return deco


def to_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ----------------------------------------------------------------- text
@transform("identity", "Pass the value through unchanged.")
def _identity(v: Any) -> Any:
    return None if is_null(v) else v


@transform("trim", "Strip surrounding whitespace; empty strings become null.", target_types=("string", "customer_ref"))
def _trim(v: Any) -> Any:
    return None if is_null(v) else as_text(v).strip()


@transform("lower", "Trim and lowercase.", target_types=("string",))
def _lower(v: Any) -> Any:
    return None if is_null(v) else as_text(v).strip().lower()


@transform("upper", "Trim and uppercase.", target_types=("string",))
def _upper(v: Any) -> Any:
    return None if is_null(v) else as_text(v).strip().upper()


@transform("normalize_email", "Trim and lowercase an email address (does not repair invalid addresses).",
           target_types=("email", "customer_ref"))
def _normalize_email(v: Any) -> Any:
    return None if is_null(v) else as_text(v).strip().lower()


class PhoneArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_country_code: str = Field("1", pattern=r"^\d{1,3}$", description="Calling code for numbers without one")


@transform("normalize_phone", "Normalize to E.164 (+<country><number>), applying a default calling code to "
           "10-digit national numbers.", PhoneArgs, ("phone",))
def _normalize_phone(v: Any, default_country_code: str = "1") -> Any:
    if is_null(v):
        return None
    s = as_text(v).strip()
    digits = re.sub(r"\D", "", s)
    if s.startswith("+") and 8 <= len(digits) <= 15:
        return "+" + digits
    if len(digits) == 10:
        return f"+{default_country_code}{digits}"
    if len(digits) == 10 + len(default_country_code) and digits.startswith(default_country_code):
        return "+" + digits
    raise TransformError(f"'{s}' is not a recognisable phone number")


# ----------------------------------------------------------------- codes
@transform("country_to_iso2", "Map country names, common abbreviations and ISO codes to ISO 3166-1 alpha-2 "
           "using a fixed alias table.", target_types=("country",))
def _country(v: Any) -> Any:
    if is_null(v):
        return None
    s = as_text(v).strip()
    if s.upper() in ISO_COUNTRIES and len(s) == 2:
        return s.upper()
    hit = COUNTRY_ALIASES.get(s.lower())
    if hit:
        return hit
    match = process.extractOne(s.lower(), list(COUNTRY_ALIASES), scorer=fuzz.ratio, score_cutoff=85)
    suggestion = {"value": COUNTRY_ALIASES[match[0]], "note": f"'{s}' is close to '{match[0]}'"} if match else None
    raise TransformError(f"'{s}' is not a known country", suggestion)


@transform("currency_code", "Trim and uppercase a currency code. Deliberately does NOT translate words like "
           "'dollars': money fields are never rewritten without review.", target_types=("currency",))
def _currency(v: Any) -> Any:
    return None if is_null(v) else as_text(v).strip().upper()


class EnumArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mapping: dict[str, str] = Field(description="source value (case-insensitive) -> canonical enum value")


@transform("map_enum", "Map source values to canonical enum values through an explicit lookup table.",
           EnumArgs, ("enum",))
def _map_enum(v: Any, mapping: dict[str, str]) -> Any:
    if is_null(v):
        return None
    s = as_text(v).strip()
    table = {k.strip().lower(): val for k, val in mapping.items()}
    if s.lower() in table:
        return table[s.lower()]
    match = process.extractOne(s.lower(), list(table), scorer=fuzz.ratio, score_cutoff=80)
    suggestion = {"value": table[match[0]], "note": f"'{s}' resembles '{match[0]}'"} if match else None
    raise TransformError(f"'{s}' is not in the approved value mapping", suggestion)


# ----------------------------------------------------------------- dates
class DateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    formats: list[str] = Field(min_length=1, description="strptime formats to try in order, or 'iso'")


@transform("parse_date", "Parse a date/time using the listed formats only (no guessing), output ISO 8601 UTC.",
           DateArgs, ("datetime",))
def _parse_date(v: Any, formats: list[str]) -> Any:
    if is_null(v):
        return None
    for fmt in formats:
        dt = try_parse_date(v, fmt)
        if dt is not None:
            return to_iso(dt)
    s = as_text(v).strip()
    alternatives = [f for f in ["iso", *DATE_FORMATS] if f not in formats and try_parse_date(s, f) is not None]
    suggestion = None
    if alternatives:
        alt = alternatives[0]
        suggestion = {"value": to_iso(try_parse_date(s, alt)), "note": f"parses with format {alt}",
                      "add_format": alt}
    raise TransformError(f"'{s}' does not match the approved date format(s) {formats}", suggestion)


class EpochArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: Literal["s", "ms"] = "s"


@transform("parse_epoch", "Convert a Unix timestamp (seconds or milliseconds) to ISO 8601 UTC.", EpochArgs, ("datetime",))
def _parse_epoch(v: Any, unit: str = "s") -> Any:
    if is_null(v):
        return None
    try:
        n = float(as_text(v).strip())
    except ValueError as exc:
        raise TransformError(f"'{v}' is not a Unix timestamp") from exc
    if unit == "ms":
        n /= 1000
    try:
        return to_iso(datetime.fromtimestamp(n, tz=UTC))
    except (OverflowError, OSError, ValueError) as exc:
        raise TransformError(f"'{v}' is out of range for a timestamp") from exc


# ----------------------------------------------------------------- numbers
class CentsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: Literal["major", "minor"] = Field(description="'major' = values are dollars/euros (12.50); 'minor' = already cents (1250)")
    decimal_separator: Literal[".", ","] = "."


@transform("to_cents", "Convert a monetary amount to integer minor units (cents). Strips currency symbols and "
           "thousands separators; rounds half-up.", CentsArgs, ("integer",))
def _to_cents(v: Any, unit: str, decimal_separator: str = ".") -> Any:
    if is_null(v):
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        d = Decimal(str(v))
    else:
        s = re.sub(r"[\s$€£]", "", as_text(v))
        if decimal_separator == ",":
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
        try:
            d = Decimal(s)
        except InvalidOperation as exc:
            raise TransformError(f"'{v}' is not a number") from exc
    if unit == "major":
        d = d * 100
    elif d != d.to_integral_value():
        raise TransformError(f"'{v}' has fractional cents but the mapping says values are already in minor units")
    return int(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@transform("to_integer", "Parse an integer (thousands separators allowed).", target_types=("integer",))
def _to_integer(v: Any) -> Any:
    if is_null(v):
        return None
    try:
        return int(Decimal(as_text(v).replace(",", "").strip()))
    except InvalidOperation as exc:
        raise TransformError(f"'{v}' is not an integer") from exc


# ----------------------------------------------------------------- API
class TransformSpecError(ValueError):
    pass


def validate_spec(spec: dict[str, Any] | None) -> dict[str, Any]:
    """Validate {name, args} against the whitelist. Returns the normalized spec."""
    if not spec:
        return {"name": "identity", "args": {}}
    name = spec.get("name")
    if name not in REGISTRY:
        raise TransformSpecError(f"Transform '{name}' is not in the approved transform library")
    try:
        args = REGISTRY[name].args_model(**(spec.get("args") or {}))
    except ValidationError as exc:
        raise TransformSpecError(f"Invalid arguments for '{name}': {exc.errors()[0]['msg']}") from exc
    return {"name": name, "args": args.model_dump()}


def apply(spec: dict[str, Any] | None, value: Any) -> Any:
    spec = validate_spec(spec)
    return REGISTRY[spec["name"]].fn(value, **spec["args"])


def catalog() -> list[dict[str, Any]]:
    """Machine-readable transform catalog (shown in the portal and sent to the model)."""
    return [
        {"name": t.name, "description": t.description, "target_types": list(t.target_types),
         "args_schema": t.args_model.model_json_schema()}
        for t in REGISTRY.values()
    ]
