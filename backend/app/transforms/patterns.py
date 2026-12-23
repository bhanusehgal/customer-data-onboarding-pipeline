"""Value-shape helpers shared by the profiler, the mapper and the transforms."""
from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^\+?[\d\s().-]{7,22}$")
INT_RE = re.compile(r"^[+-]?\d+$")
DECIMAL_RE = re.compile(r"^[+-]?(\d{1,3}(,\d{3})+|\d+)?(\.\d+)?$")
EU_DECIMAL_RE = re.compile(r"^[+-]?(\d{1,3}(\.\d{3})+|\d+),\d+$")
PREFIXED_ID_RE = re.compile(r"^[A-Za-z]{1,5}[-_]?\d{2,}$")
CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")

DATE_FORMATS = [
    "%Y-%m-%d", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
    "%m/%d/%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y/%m/%d", "%d-%m-%Y", "%m-%d-%Y", "%m/%d/%y", "%d/%m/%y",
    "%m/%d/%Y %H:%M", "%d/%m/%Y %H:%M", "%d.%m.%Y %H:%M", "%b %d, %Y", "%d %b %Y", "%Y%m%d",
]

COUNTRY_ALIASES: dict[str, str] = {
    "us": "US", "usa": "US", "u.s.": "US", "u.s.a.": "US", "united states": "US", "united states of america": "US",
    "america": "US", "estados unidos": "US", "vereinigte staaten": "US",
    "gb": "GB", "uk": "GB", "u.k.": "GB", "united kingdom": "GB", "great britain": "GB", "england": "GB",
    "grossbritannien": "GB", "reino unido": "GB",
    "de": "DE", "germany": "DE", "deutschland": "DE", "alemania": "DE",
    "fr": "FR", "france": "FR", "frankreich": "FR", "francia": "FR",
    "es": "ES", "spain": "ES", "españa": "ES", "espana": "ES", "spanien": "ES",
    "nl": "NL", "netherlands": "NL", "the netherlands": "NL", "holland": "NL", "niederlande": "NL", "países bajos": "NL",
    "ca": "CA", "canada": "CA", "kanada": "CA", "canadá": "CA",
    "au": "AU", "australia": "AU", "australien": "AU",
    "in": "IN", "india": "IN", "indien": "IN",
    "sg": "SG", "singapore": "SG", "singapur": "SG",
    "ie": "IE", "ireland": "IE", "it": "IT", "italy": "IT", "italien": "IT", "italia": "IT",
    "ch": "CH", "switzerland": "CH", "schweiz": "CH", "suiza": "CH", "at": "AT", "austria": "AT", "österreich": "AT",
    "se": "SE", "sweden": "SE", "be": "BE", "belgium": "BE", "pt": "PT", "portugal": "PT", "jp": "JP", "japan": "JP",
    "br": "BR", "brazil": "BR", "brasil": "BR", "mx": "MX", "mexico": "MX", "méxico": "MX", "dk": "DK", "denmark": "DK",
    "no": "NO", "norway": "NO", "fi": "FI", "finland": "FI", "pl": "PL", "poland": "PL", "nz": "NZ", "new zealand": "NZ",
    "za": "ZA", "south africa": "ZA", "ae": "AE", "united arab emirates": "AE", "uae": "AE", "hk": "HK", "hong kong": "HK",
}
ISO_COUNTRIES = set(COUNTRY_ALIASES.values())
ISO_CURRENCIES = {"USD", "EUR", "GBP", "CAD", "AUD", "INR", "SGD", "CHF", "JPY", "SEK", "NOK", "DKK", "PLN", "BRL",
                  "MXN", "NZD", "ZAR", "AED", "HKD", "CNY"}
CURRENCY_ALIASES = {"DOLLARS": "USD", "DOLLAR": "USD", "US$": "USD", "$": "USD", "EURO": "EUR", "EUROS": "EUR",
                    "€": "EUR", "POUNDS": "GBP", "POUND": "GBP", "£": "GBP", "STERLING": "GBP", "RUPEES": "INR"}


def is_null(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def as_text(v: Any) -> str:
    return v if isinstance(v, str) else str(v)


def is_epoch(v: Any) -> str | None:
    """Return 's' or 'ms' if v looks like a Unix timestamp in a plausible range (2000-2040)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) or (isinstance(v, str) and INT_RE.match(v.strip())):
        n = float(v)
        if 946_684_800 <= n <= 2_208_988_800:
            return "s"
        if 946_684_800_000 <= n <= 2_208_988_800_000:
            return "ms"
    return None


def try_parse_date(value: Any, fmt: str) -> datetime | None:
    s = as_text(value).strip()
    try:
        if fmt == "iso":
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        else:
            dt = datetime.strptime(s, fmt)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def date_format_scores(values: list[Any]) -> list[dict[str, Any]]:
    """For each known format, the fraction of values it parses. Sorted best-first."""
    vals = [v for v in values if not is_null(v)]
    if not vals:
        return []
    out = []
    for fmt in ["iso", *DATE_FORMATS]:
        ok = sum(1 for v in vals if try_parse_date(v, fmt) is not None)
        if ok:
            out.append({"format": fmt, "match": round(ok / len(vals), 4)})
    out.sort(key=lambda d: (-d["match"], 0 if d["format"] == "iso" else 1))
    return out


def looks_like_phone(v: Any) -> bool:
    s = as_text(v).strip()
    if not PHONE_RE.match(s):
        return False
    digits = sum(ch.isdigit() for ch in s)
    return 10 <= digits <= 15


def looks_like_decimal(v: Any) -> bool:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return True
    s = as_text(v).strip().replace("$", "").replace("€", "").replace("£", "")
    return bool(s) and (bool(DECIMAL_RE.match(s)) or bool(EU_DECIMAL_RE.match(s))) and any(c.isdigit() for c in s)


def normalize_header(name: str) -> str:
    """'E-mail Addr' -> 'e mail addr', 'crt_dt' -> 'crt dt', 'customer.ref' -> 'customer ref'."""
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    s = s.lower().replace("#", " number ").replace("№", " number ")
    s = re.sub(r"[^a-z0-9äöüßáéíóúñ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()
