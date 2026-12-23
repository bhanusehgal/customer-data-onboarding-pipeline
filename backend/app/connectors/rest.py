"""Paginated REST connector with retries, backoff and Retry-After support."""
from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import httpx
import structlog
from tenacity import RetryError, Retrying, retry_if_exception, stop_after_attempt, wait_exponential

from app.config import get_settings
from app.connectors.base import ConnectorError, Record, flatten

log = structlog.get_logger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
ClientFactory = Callable[[str], httpx.Client]


class RetryableHTTPError(Exception):
    def __init__(self, status: int, retry_after: float | None = None):
        super().__init__(f"HTTP {status}")
        self.status = status
        self.retry_after = retry_after


def _retryable(exc: BaseException) -> bool:
    return isinstance(exc, (RetryableHTTPError, httpx.TransportError))


def pull_paginated(options: dict[str, Any], client_factory: ClientFactory, on_retry: Callable[[int, str], None] | None = None) -> tuple[list[Record], dict[str, Any]]:
    """Fetch every page from a REST endpoint. Returns (records, stats)."""
    settings = get_settings()
    base_url = os.getenv(options.get("base_url_env", ""), "") or options.get("default_base_url", "")
    path = options.get("path", "/")
    page_size = int(options.get("page_size", 100))
    records_key = options.get("records_key", "data")
    next_key = options.get("next_page_key", "next_page")
    headers = {}
    token_env = options.get("auth_header_env")
    if token_env and os.getenv(token_env):
        headers["Authorization"] = f"Bearer {os.environ[token_env]}"

    stats = {"pages": 0, "requests": 0, "retries": 0}
    records: list[Record] = []
    client = client_factory(base_url)
    page: Any = 1
    try:
        while page is not None:
            def fetch(p: Any = page) -> dict[str, Any]:
                stats["requests"] += 1
                resp = client.get(path, params={"page": p, "page_size": page_size}, headers=headers)
                if resp.status_code in RETRYABLE_STATUS:
                    ra = resp.headers.get("Retry-After")
                    raise RetryableHTTPError(resp.status_code, float(ra) if ra else None)
                if resp.status_code >= 400:
                    raise ConnectorError(f"Billing API returned HTTP {resp.status_code}: {resp.text[:200]}")
                return resp.json()

            def before_sleep(rs, p: Any = page) -> None:
                stats["retries"] += 1
                exc = rs.outcome.exception()
                log.warning("rest_retry", attempt=rs.attempt_number, error=str(exc), page=p)
                if on_retry:
                    on_retry(rs.attempt_number, str(exc))

            def wait_fn(rs) -> float:
                exc = rs.outcome.exception()
                base = wait_exponential(multiplier=0.1, max=settings.http_retry_max_wait)(rs)
                if isinstance(exc, RetryableHTTPError) and exc.retry_after is not None:
                    return min(exc.retry_after, settings.http_retry_max_wait)
                return base

            retrying = Retrying(stop=stop_after_attempt(settings.http_retry_attempts), wait=wait_fn,
                                retry=retry_if_exception(_retryable), before_sleep=before_sleep, reraise=False)
            try:
                payload = retrying(fetch)
            except RetryError as exc:
                raise ConnectorError(f"Billing API still failing after {settings.http_retry_attempts} attempts "
                                     f"({exc.last_attempt.exception()})") from exc
            stats["pages"] += 1
            batch = payload.get(records_key, [])
            records.extend(flatten(r) for r in batch)
            page = payload.get(next_key)
    finally:
        client.close()
    if not records:
        raise ConnectorError("API returned no records")
    return records, stats
