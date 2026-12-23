"""A mock of the customer's billing REST API: paginated, with optional failure
injection (500s and 429s with Retry-After) to exercise the connector's retries."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from app.config import REPO_DIR, get_settings

router = APIRouter(prefix="/mock/billing", tags=["mock billing API"])

DEFAULT_DATA = REPO_DIR / "data" / "samples" / "billing_invoices.json"
_dataset: list[dict[str, Any]] | None = None
_counter = 0
_lock = threading.Lock()


def set_mock_dataset(records: list[dict[str, Any]] | None = None, path: Path | None = None) -> None:
    """Swap the data the mock serves (the eval harness uses one dataset per scenario)."""
    global _dataset, _counter
    if path is not None:
        records = json.loads(Path(path).read_text(encoding="utf-8"))
    _dataset = records
    _counter = 0


def _data() -> list[dict[str, Any]]:
    global _dataset
    if _dataset is None:
        _dataset = json.loads(DEFAULT_DATA.read_text(encoding="utf-8")) if DEFAULT_DATA.exists() else []
    return _dataset


@router.get("/invoices", summary="List invoices (paginated)")
def list_invoices(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=500)):
    global _counter
    fail_every = get_settings().mock_api_fail_every
    with _lock:
        _counter += 1
        n = _counter
    if fail_every and n % fail_every == 0:
        if (n // fail_every) % 2:
            return JSONResponse({"error": "rate limited"}, status_code=429, headers={"Retry-After": "0.05"})
        return JSONResponse({"error": "upstream timeout"}, status_code=500)
    data = _data()
    start = (page - 1) * page_size
    chunk = data[start:start + page_size]
    next_page = page + 1 if start + page_size < len(data) else None
    return {"data": chunk, "page": page, "page_size": page_size, "total": len(data), "next_page": next_page}
