"""Run lifecycle: ingest -> profile (+drift) -> propose -> [human approval] -> execute -> reprocess."""
from __future__ import annotations

import hashlib
import time
from contextlib import contextmanager
from typing import Any

import httpx
import structlog
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.catalog import get_source, load_canonical_schema
from app.connectors.registry import ConnectorError, parse_file, pull_paginated
from app.drift.detector import detect_drift
from app.mapping import registry
from app.mapping.service import propose_mapping
from app.models import ExceptionRecord, MappingSpec, Run, StagedRecord
from app.observability import alerts, metrics
from app.pipeline.processor import Processor, apply_mapping, summarize
from app.profiling.profiler import fingerprint, fingerprint_hash, profile_records

log = structlog.get_logger(__name__)


class PipelineError(Exception):
    def __init__(self, message: str, status: int = 400, details: Any = None):
        super().__init__(message)
        self.message, self.status, self.details = message, status, details


@contextmanager
def stage(run: Run, name: str):
    started = time.perf_counter()
    structlog.contextvars.bind_contextvars(stage=name)
    try:
        yield
    finally:
        elapsed = time.perf_counter() - started
        run.timings = {**(run.timings or {}), name: round(elapsed, 4)}
        metrics.STAGE_SECONDS.labels(name).observe(elapsed)
        structlog.contextvars.unbind_contextvars("stage")


def _drift_against_latest(session: Session, run: Run) -> None:
    spec = registry.latest_approved(session, run.source)
    if spec is None or spec.fingerprint_hash == run.fingerprint_hash:
        run.drift = {"detected": False, "against_version": spec.version if spec else None, "summary": "no schema changes"
                     if spec else "no approved mapping yet"}
        return
    entity = load_canonical_schema().entity(run.entity)
    report = detect_drift(spec.fingerprint, run.fingerprint, spec.fields, entity, run.profile)
    report["against_version"] = spec.version
    report["against_spec_id"] = spec.id
    run.drift = report
    if report["detected"]:
        metrics.DRIFT.labels(run.source, str(report["blocking"]).lower()).inc()
        alerts.fire(session, "drift_blocking" if report["blocking"] else "drift_detected",
                    f"{run.source}: schema drift vs mapping v{spec.version}: {report['summary']}",
                    run_id=run.id, source=run.source)


def _create_run(session: Session, source: str, records: list[dict[str, Any]], content_hash: str, origin: str,
                filename: str | None, extra_summary: dict[str, Any] | None = None) -> Run:
    sdef = get_source(source)
    run = Run(source=source, entity=sdef.entity, origin=origin, filename=filename, content_hash=content_hash,
              record_count=len(records), fingerprint_hash="", status="profiled", summary=extra_summary or {})
    structlog.contextvars.bind_contextvars(run_id=run.id, source=source)
    with stage(run, "profile"):
        run.profile = profile_records(records)
        run.fingerprint = fingerprint(run.profile)
        run.fingerprint_hash = fingerprint_hash(run.fingerprint)
    session.add(run)
    session.flush()
    with stage(run, "stage_records"):
        session.add_all(StagedRecord(run_id=run.id, source=source, entity=sdef.entity, row_number=i + 1, raw=r)
                        for i, r in enumerate(records))
    with stage(run, "drift"):
        _drift_against_latest(session, run)
    log.info("run_ingested", records=len(records), origin=origin, drift=run.drift.get("summary") if run.drift else None)
    return run


def ingest_upload(session: Session, source: str, filename: str, content: bytes) -> tuple[Run, bool]:
    """Returns (run, deduplicated). Re-uploading the same bytes returns the original run."""
    sdef = get_source(source)
    digest = hashlib.sha256(content).hexdigest()
    existing = session.scalars(select(Run).where(Run.source == source, Run.content_hash == digest)
                               .order_by(Run.created_at.desc())).first()
    if existing:
        return existing, True
    try:
        records = parse_file(filename, content, sdef.connector.options)
    except ConnectorError as exc:
        raise PipelineError(str(exc), 422) from exc
    return _create_run(session, source, records, digest, "upload", filename), False


def ingest_pull(session: Session, source: str, client_factory) -> tuple[Run, bool]:
    sdef = get_source(source)
    if sdef.connector.type != "rest":
        raise PipelineError(f"Source '{source}' is file-based; upload a file instead", 400)

    def on_retry(attempt: int, error: str) -> None:
        metrics.HTTP_RETRIES.labels(source).inc()

    try:
        records, stats = pull_paginated(sdef.connector.options, client_factory, on_retry)
    except ConnectorError as exc:
        alerts.fire(session, "connector_retry_exhausted", f"{source}: {exc}", source=source)
        session.commit()
        raise PipelineError(str(exc), 502) from exc
    import json
    digest = hashlib.sha256(json.dumps(records, sort_keys=True, default=str).encode()).hexdigest()
    existing = session.scalars(select(Run).where(Run.source == source, Run.content_hash == digest)
                               .order_by(Run.created_at.desc())).first()
    if existing:
        return existing, True
    return _create_run(session, source, records, digest, "pull", None, {"connector": stats}), False


def propose(session: Session, run: Run, mode: str | None = None) -> MappingSpec:
    entity = load_canonical_schema().entity(run.entity)
    structlog.contextvars.bind_contextvars(run_id=run.id, source=run.source)
    with stage(run, "propose"):
        fields, meta = propose_mapping(session, run.source, entity, run.profile, run.fingerprint_hash, mode)
    if meta.get("fallback_reason"):
        alerts.fire(session, "llm_unavailable", f"Mapping for {run.source} used the rule-based mapper: "
                    f"{meta['fallback_reason']}", run_id=run.id)
    parent = registry.latest_approved(session, run.source)
    notes = None
    if parent and run.drift and run.drift.get("detected"):
        notes = f"Re-proposed after drift vs v{parent.version}: {run.drift.get('summary')}"
    spec = registry.create_draft(session, source=run.source, entity=run.entity, fields=fields,
                                 fingerprint=run.fingerprint, fingerprint_hash=run.fingerprint_hash,
                                 mapper_mode=meta["mode"], run_id=run.id, notes=notes)
    spec_meta = {k: v for k, v in meta.items() if k != "mode"}
    run.summary = {**(run.summary or {}), "proposal": {"spec_id": spec.id, "version": spec.version, **spec_meta}}
    if run.status == "profiled":
        run.status = "proposed"
    return spec


def execute(session: Session, run: Run, spec_id: str | None = None) -> dict[str, Any]:
    structlog.contextvars.bind_contextvars(run_id=run.id, source=run.source)
    spec = session.get(MappingSpec, spec_id) if spec_id else registry.latest_approved(session, run.source)
    if spec is None or spec.source != run.source:
        raise PipelineError(f"No approved mapping for source '{run.source}'. Propose and approve one first.", 409)
    if spec.status not in ("approved", "superseded"):
        raise PipelineError(f"Mapping v{spec.version} is '{spec.status}'; only approved mappings can run.", 409)
    if run.status == "completed" and run.mapping_spec_id == spec.id:
        return {"run_id": run.id, "status": run.status, "idempotent_replay": True, **run.summary.get("execution", {})}

    entity = load_canonical_schema().entity(run.entity)
    if spec.fingerprint_hash != run.fingerprint_hash:
        report = detect_drift(spec.fingerprint, run.fingerprint, spec.fields, entity, run.profile)
        report.update(against_version=spec.version, against_spec_id=spec.id)
        run.drift = report
        if report["blocking"]:
            run.status = "blocked_drift"
            alerts.fire(session, "drift_blocking", f"{run.source}: run blocked, mapping v{spec.version} no longer fits: "
                        f"{report['summary']}", run_id=run.id, source=run.source)
            metrics.RUNS.labels(run.source, "blocked_drift").inc()
            session.commit()
            raise PipelineError("Schema drift breaks required fields of the approved mapping; "
                                "re-propose and approve a new mapping version.", 409, report)

    try:
        # Re-running with a different mapping: start this run's records over.
        session.execute(delete(ExceptionRecord).where(ExceptionRecord.run_id == run.id))
        records = session.scalars(select(StagedRecord).where(StagedRecord.run_id == run.id)
                                  .order_by(StagedRecord.row_number)).all()
        fields = registry.active_fields(spec)
        proc = Processor(session, run, entity, fields)
        run.status, run.mapping_spec_id = "executing", spec.id
        initial: dict[int, list] = {}
        with stage(run, "transform"):
            for rec in records:
                rec.status = "pending"
                rec.candidate, initial[rec.id] = apply_mapping(rec.raw, fields, entity)
        first_seen = proc._first_seen(records)
        with stage(run, "validate_load"):
            for rec in records:
                issues, cid = proc.evaluate(rec, first_seen, initial[rec.id])
                proc.route(rec, issues, cid)
        session.flush()
        summary = {**summarize(session, run), "inserted": proc.stats["inserted"], "updated": proc.stats["updated"],
                   "unchanged": proc.stats["unchanged"], "warnings": proc.stats["warnings"],
                   "exceptions_by_rule": dict(proc.by_rule), "mapping_version": spec.version}
        run.summary = {**(run.summary or {}), "execution": summary}
        run.status = "completed"
        metrics.RUNS.labels(run.source, "completed").inc()
        if summary["exception_rate"] > _threshold():
            alerts.fire(session, "high_exception_rate", f"{run.source}: {summary['exception_rate']:.0%} of records "
                        f"quarantined (threshold {_threshold():.0%})", run_id=run.id, source=run.source)
        log.info("run_executed", loaded=summary["loaded"], quarantined=summary["quarantined"],
                 exception_rate=summary["exception_rate"])
        return {"run_id": run.id, "status": run.status, "idempotent_replay": False, **summary}
    except PipelineError:
        raise
    except Exception as exc:
        session.rollback()
        run = session.get(Run, run.id)
        run.status, run.error = "failed", f"{type(exc).__name__}: {exc}"
        metrics.RUNS.labels(run.source, "failed").inc()
        alerts.fire(session, "run_failed", f"{run.source}: run failed: {exc}", run_id=run.id)
        session.commit()
        log.exception("run_failed")
        raise PipelineError(f"Run failed: {exc}", 500) from exc


def _threshold() -> float:
    from app.config import get_settings

    return get_settings().alert_exception_rate


def reprocess(session: Session, run_id: str | None = None, source: str | None = None) -> dict[str, Any]:
    """Re-validate quarantined records (after fixes, or after a missing customer file has landed)."""
    q = select(StagedRecord).where(StagedRecord.status == "quarantined")
    if run_id:
        q = q.where(StagedRecord.run_id == run_id)
    if source:
        q = q.where(StagedRecord.source == source)
    pending = session.scalars(q.order_by(StagedRecord.run_id, StagedRecord.row_number)).all()
    schema = load_canonical_schema()
    totals = {"reprocessed": 0, "loaded": 0, "still_quarantined": 0, "runs": []}
    by_run: dict[str, list[StagedRecord]] = {}
    for rec in pending:
        by_run.setdefault(rec.run_id, []).append(rec)
    # parents first (customers before invoices/tickets) so references resolve
    order = sorted(by_run, key=lambda rid: get_source(session.get(Run, rid).source).load_order)
    for rid in order:
        run = session.get(Run, rid)
        spec = session.get(MappingSpec, run.mapping_spec_id)
        entity = schema.entity(run.entity)
        proc = Processor(session, run, entity, registry.active_fields(spec))
        all_records = session.scalars(select(StagedRecord).where(StagedRecord.run_id == rid)).all()
        first_seen = proc._first_seen(all_records)
        for rec in by_run[rid]:
            session.query(ExceptionRecord).filter(ExceptionRecord.staged_record_id == rec.id,
                                                  ExceptionRecord.status == "open").update({"status": "superseded"})
            issues, cid = proc.evaluate(rec, first_seen)
            proc.route(rec, issues, cid)
        session.flush()
        exec_summary = {**(run.summary or {}).get("execution", {}), **summarize(session, run)}
        run.summary = {**run.summary, "execution": exec_summary}
        totals["reprocessed"] += len(by_run[rid])
        totals["loaded"] += proc.stats["loaded"]
        totals["still_quarantined"] += proc.stats["quarantined"]
        totals["runs"].append({"run_id": rid, "source": run.source, "loaded": proc.stats["loaded"],
                               "still_quarantined": proc.stats["quarantined"]})
    return totals


def http_client_factory(app) -> Any:
    """Return a factory that builds HTTP clients for REST sources. 'inprocess' talks to
    this app's own mock API without a network hop (works in tests and the demo)."""
    def factory(base_url: str) -> httpx.Client:
        if not base_url or base_url == "inprocess":
            from fastapi.testclient import TestClient

            return TestClient(app, base_url="http://inprocess")
        return httpx.Client(base_url=base_url, timeout=15)
    return factory
