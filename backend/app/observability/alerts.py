"""Alerting: persist, log, count, and (optionally) post to a Slack-compatible webhook.

AlertSink is the seam for production: swap the webhook for PagerDuty/Opsgenie/SNS
without touching the pipeline (see docs/runbook.md for each alert's playbook)."""
from __future__ import annotations

from typing import Any

import httpx
import structlog
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Alert
from app.observability import metrics

log = structlog.get_logger(__name__)

# kind -> severity
ALERT_KINDS = {
    "run_failed": "critical",
    "drift_blocking": "critical",
    "drift_detected": "warning",
    "high_exception_rate": "warning",
    "connector_retry_exhausted": "critical",
    "llm_unavailable": "info",
}


def fire(session: Session, kind: str, message: str, run_id: str | None = None, **context: Any) -> Alert:
    severity = ALERT_KINDS.get(kind, "warning")
    alert = Alert(kind=kind, severity=severity, message=message, context=context, run_id=run_id)
    session.add(alert)
    session.flush()
    metrics.ALERTS.labels(kind, severity).inc()
    log.warning("alert", kind=kind, severity=severity, message=message, run_id=run_id, **context)
    url = get_settings().alert_webhook_url
    if url:
        try:
            httpx.post(url, json={"text": f"[{severity.upper()}] {kind}: {message}", "run_id": run_id, **context}, timeout=5)
            alert.delivered = True
        except httpx.HTTPError as exc:  # never let alert delivery break the pipeline
            log.error("alert_delivery_failed", kind=kind, error=str(exc))
    return alert
