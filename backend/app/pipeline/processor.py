"""Record-level processing: apply an approved mapping, resolve identity, validate,
then load valid records (idempotent upsert) or quarantine them with exceptions."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.catalog import EntityDef, load_business_rules
from app.identity.resolver import IdentityResolver, platform_customer_id
from app.models import CanonicalRecord, ExceptionRecord, Run, StagedRecord
from app.observability import metrics
from app.transforms.library import TransformError, apply
from app.validation.issues import Issue
from app.validation.rules import (
    check_business,
    check_duplicate,
    check_required,
    check_types,
    compile_rules,
    natural_key,
)

INTERNAL = ("_transform_failed", "_customer_override", "_patched")


def apply_mapping(raw: dict[str, Any], fields: list[dict[str, Any]], entity: EntityDef) -> tuple[dict[str, Any], list[Issue]]:
    candidate: dict[str, Any] = {name: None for name in entity.fields}
    issues: list[Issue] = []
    failed: list[str] = []
    for f in fields:
        target = f["target_field"]
        try:
            candidate[target] = apply(f.get("transform"), raw.get(f["source_column"]))
        except TransformError as exc:
            failed.append(target)
            fix = None
            if exc.suggestion and "value" in exc.suggestion:
                fix = {"action": "set", "field": target, "value": exc.suggestion["value"], "confidence": "medium",
                       "note": exc.suggestion.get("note")}
            issues.append(Issue("TRANSFORM_FAILED", "error", target,
                                f"{f['source_column']}: {exc.message}", fix, {"source_column": f["source_column"]}))
    if failed:
        candidate["_transform_failed"] = failed
    return candidate, issues


def transform_issues(rec: StagedRecord, fields: list[dict[str, Any]], entity: EntityDef) -> list[Issue]:
    """Re-derive transform failures for fields that are still unresolved (used on reprocess)."""
    failed = set((rec.candidate or {}).get("_transform_failed", []))
    if not failed:
        return []
    subset = [f for f in fields if f["target_field"] in failed]
    _, issues = apply_mapping(rec.raw, subset, entity)
    return issues


def content_hash(data: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


class Processor:
    def __init__(self, session: Session, run: Run, entity: EntityDef, fields: list[dict[str, Any]]):
        self.session = session
        self.run = run
        self.entity = entity
        self.fields = fields
        self.resolver = IdentityResolver(session)
        self.rules = compile_rules(load_business_rules()).get(entity.name, [])
        self.stats: Counter[str] = Counter()
        self.by_rule: Counter[str] = Counter()

    # ---------------------------------------------------------------- helpers
    def _count_related(self, customer_id: str | None) -> Any:
        def count_related(entity: str, **filters: Any) -> int:
            if not customer_id:
                return 0
            rows = self.session.scalars(select(CanonicalRecord).where(CanonicalRecord.entity == entity,
                                                                      CanonicalRecord.customer_id == customer_id)).all()
            return sum(all(r.data.get(k) == v for k, v in filters.items()) for r in rows)
        return count_related

    def _first_seen(self, records: list[StagedRecord]) -> dict[str, tuple[dict[str, Any], int]]:
        first: dict[str, tuple[dict[str, Any], int]] = {}
        for r in sorted(records, key=lambda r: r.row_number):
            if r.status == "ignored" or r.candidate is None:
                continue
            key = natural_key(r.candidate, self.entity)
            if key and key not in first:
                first[key] = (r.candidate, r.row_number)
        return first

    # ---------------------------------------------------------------- core
    def evaluate(self, rec: StagedRecord, first_seen: dict[str, tuple[dict[str, Any], int]],
                 initial_issues: list[Issue] | None = None) -> tuple[list[Issue], str | None]:
        cand = rec.candidate or {}
        issues = list(initial_issues if initial_issues is not None else transform_issues(rec, self.fields, self.entity))
        skip = set(cand.get("_transform_failed", []))
        issues += check_required(cand, self.entity, skip)
        issues += check_types(cand, self.entity, skip | {i.field for i in issues if i.field})

        key = natural_key(cand, self.entity)
        rec.natural_key = key
        if key and key in first_seen and first_seen[key][1] != rec.row_number:
            dup = check_duplicate(cand, first_seen[key][0], first_seen[key][1], key)
            if dup:
                issues.append(dup)

        customer_id: str | None = None
        if self.entity.name == "customer":
            if cand.get("source_customer_id"):
                customer_id = platform_customer_id(cand["source_customer_id"])
        elif self.entity.references_customer and "customer_ref" not in skip:
            customer_id, _tier, id_issue = self.resolver.resolve(cand.get("customer_ref"), cand.get("_customer_override"))
            if id_issue:
                issues.append(id_issue)
        rec.customer_id = customer_id

        # Business rules always run, so a reviewer sees every problem with a record at once;
        # rules on fields that already failed a type/transform check are skipped.
        errored_fields = {i.field for i in issues if i.severity == "error" and i.field} - {"customer_ref"}
        issues += [i for i in check_business(cand, self.entity, self.rules, {"count_related": self._count_related(customer_id)})
                   if not (i.field and i.field in errored_fields)]
        return issues, customer_id

    def load(self, rec: StagedRecord, customer_id: str | None, warnings: list[Issue]) -> str:
        data = {k: v for k, v in (rec.candidate or {}).items() if k not in INTERNAL}
        if customer_id:
            data["customer_id"] = customer_id
        key = rec.natural_key or f"{self.run.source}:{rec.row_number}"
        h = content_hash(data)
        existing = self.session.scalar(select(CanonicalRecord).where(CanonicalRecord.entity == self.entity.name,
                                                                     CanonicalRecord.natural_key == key))
        flags = sorted({w.rule_id for w in warnings})
        if existing is None:
            self.session.add(CanonicalRecord(entity=self.entity.name, natural_key=key, customer_id=customer_id, data=data,
                                             flags=flags, content_hash=h, source=self.run.source, run_id=self.run.id))
            outcome = "inserted"
        elif existing.content_hash == h:
            outcome = "unchanged"
        else:
            existing.data, existing.content_hash, existing.flags = data, h, flags
            existing.customer_id, existing.run_id = customer_id, self.run.id
            existing.version += 1
            outcome = "updated"
        if self.entity.name == "customer" and customer_id:
            self.session.flush()
            self.resolver.register(customer_id, data, self.run.source)
        rec.status = "loaded"
        return outcome

    def record_exceptions(self, rec: StagedRecord, issues: list[Issue]) -> None:
        ref = rec.natural_key or f"row {rec.row_number}"
        for i in issues:
            self.session.add(ExceptionRecord(run_id=self.run.id, staged_record_id=rec.id, source=self.run.source,
                                             entity=self.entity.name, record_ref=ref, rule_id=i.rule_id,
                                             severity=i.severity, field=i.field, reason=i.reason,
                                             suggested_fix=i.suggested_fix))
            self.by_rule[i.rule_id] += 1
            metrics.EXCEPTIONS.labels(self.run.source, i.rule_id, i.severity).inc()

    def route(self, rec: StagedRecord, issues: list[Issue], customer_id: str | None) -> None:
        errors = [i for i in issues if i.severity == "error"]
        warnings = [i for i in issues if i.severity == "warn"]
        if errors:
            rec.status = "quarantined"
            self.stats["quarantined"] += 1
            metrics.RECORDS.labels(self.run.source, "quarantined").inc()
        else:
            outcome = self.load(rec, customer_id, warnings)
            self.stats["loaded"] += 1
            self.stats[outcome] += 1
            metrics.RECORDS.labels(self.run.source, outcome).inc()
        if warnings:
            self.stats["warnings"] += len(warnings)
        self.record_exceptions(rec, issues)


def summarize(session: Session, run: Run) -> dict[str, Any]:
    counts = dict(session.execute(select(StagedRecord.status, func.count()).where(StagedRecord.run_id == run.id)
                                  .group_by(StagedRecord.status)).all())
    open_by_rule = dict(session.execute(
        select(ExceptionRecord.rule_id, func.count()).where(ExceptionRecord.run_id == run.id,
                                                            ExceptionRecord.status == "open")
        .group_by(ExceptionRecord.rule_id)).all())
    total = sum(counts.values()) or 1
    return {
        "records": sum(counts.values()), "loaded": counts.get("loaded", 0), "quarantined": counts.get("quarantined", 0),
        "ignored": counts.get("ignored", 0), "pending": counts.get("pending", 0),
        "exception_rate": round(counts.get("quarantined", 0) / total, 4), "open_exceptions_by_rule": open_by_rule,
    }
