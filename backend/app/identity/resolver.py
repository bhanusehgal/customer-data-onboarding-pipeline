"""Cross-system customer identity resolution.

Tiers (deterministic, in order):
  1. ID match after normalization ("CUST-00123", "123", "C0123" -> "123")
  2. exact email match
  3. email-domain match -> NOT auto-linked: raised as an exception with a suggested link
Ambiguous or missing matches go to the exception queue; nothing is ever merged silently.
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CanonicalRecord, CustomerCrosswalk
from app.transforms.patterns import EMAIL_RE
from app.validation.issues import Issue

NAMESPACE = uuid.UUID("6f1c1f9e-3b7a-4f6e-9a57-0d7c2b9a4e11")
AMBIGUOUS = "__ambiguous__"
FREE_MAIL = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "proton.me"}


def normalize_id(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    digits = re.sub(r"\D", "", s)
    if digits:
        return digits.lstrip("0") or "0"
    return s.lower() or None


def platform_customer_id(source_customer_id: Any) -> str:
    return "cus_" + uuid.uuid5(NAMESPACE, normalize_id(source_customer_id) or "").hex[:16]


class IdentityResolver:
    def __init__(self, session: Session):
        self.session = session
        self._cache: dict[tuple[str, str], str | None] = {}

    def _lookup(self, key_type: str, key: str) -> str | None:
        ck = (key_type, key)
        if ck not in self._cache:
            row = self.session.scalar(select(CustomerCrosswalk).where(CustomerCrosswalk.key_type == key_type,
                                                                      CustomerCrosswalk.key == key))
            self._cache[ck] = row.customer_id if row else None
        return self._cache[ck]

    def _customer_name(self, customer_id: str) -> str | None:
        rec = self.session.scalar(select(CanonicalRecord).where(CanonicalRecord.entity == "customer",
                                                                CanonicalRecord.customer_id == customer_id))
        return rec.data.get("legal_name") if rec else None

    def register(self, customer_id: str, data: dict[str, Any], source: str) -> None:
        keys = [("id", normalize_id(data.get("source_customer_id")))]
        email = (data.get("email") or "").lower()
        if email and EMAIL_RE.match(email):
            keys.append(("email", email))
            domain = email.split("@", 1)[1]
            if domain not in FREE_MAIL:
                keys.append(("domain", domain))
        for key_type, key in keys:
            if not key:
                continue
            existing = self.session.scalar(select(CustomerCrosswalk).where(CustomerCrosswalk.key_type == key_type,
                                                                           CustomerCrosswalk.key == key))
            if existing is None:
                self.session.add(CustomerCrosswalk(customer_id=customer_id, key_type=key_type, key=key, source=source))
                self._cache[(key_type, key)] = customer_id
            elif existing.customer_id != customer_id and key_type == "domain":
                existing.customer_id = AMBIGUOUS  # two customers share a domain: never match on it
                self._cache[(key_type, key)] = AMBIGUOUS
        self.session.flush()

    def resolve(self, ref: Any, override: str | None = None) -> tuple[str | None, str | None, Issue | None]:
        """Returns (customer_id, tier, issue)."""
        if override:
            return override, "manual", None
        if ref is None or str(ref).strip() == "":
            return None, None, None  # the required-field rule reports this
        s = str(ref).strip()
        if "@" in s:
            email = s.lower()
            cid = self._lookup("email", email)
            if cid:
                return cid, "email", None
            domain = email.split("@", 1)[1]
            dcid = self._lookup("domain", domain) if domain not in FREE_MAIL else None
            if dcid == AMBIGUOUS:
                return None, None, Issue("AMBIGUOUS_CUSTOMER_MATCH", "error", "customer_ref",
                                         f"'{s}' shares its domain with several customers; cannot pick one automatically",
                                         {"action": "manual", "note": "Ask the customer which account this requester belongs to."})
            if dcid:
                name = self._customer_name(dcid)
                return None, None, Issue(
                    "IDENTITY_DOMAIN_MATCH", "error", "customer_ref",
                    f"No customer has email '{s}', but its domain @{domain} belongs to {name or dcid}",
                    {"action": "link_customer", "customer_id": dcid, "confidence": "medium",
                     "note": f"Link to {name or dcid} (same email domain). Confirm before applying."})
            return None, None, Issue("REFERENTIAL_ORPHAN", "error", "customer_ref",
                                     f"No customer matches email '{s}' or its domain", None)
        nid = normalize_id(s)
        cid = self._lookup("id", nid) if nid else None
        if cid:
            return cid, "id", None
        return None, None, Issue("REFERENTIAL_ORPHAN", "error", "customer_ref",
                                 f"Customer reference '{s}' (normalized '{nid}') does not match any onboarded customer",
                                 {"action": "manual", "note": "If the customer file is still loading, reprocess after "
                                  "it lands; otherwise request the missing customer from the CRM."})
