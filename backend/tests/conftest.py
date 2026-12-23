"""Test setup: every test gets a fresh SQLite DB, offline heuristic mapping, fast retries."""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("MAPPER_MODE", "heuristic")
os.environ.setdefault("LOG_JSON", "false")
os.environ.setdefault("LOG_LEVEL", "WARNING")
os.environ.setdefault("HTTP_RETRY_MAX_WAIT", "0.01")
os.environ.pop("ANTHROPIC_API_KEY", None)

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))  # for data.generator

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db, models  # noqa: E402,F401  (models registers the tables)
from app.config import get_settings  # noqa: E402
from app.mock_api import billing  # noqa: E402

SAMPLES = REPO / "data" / "samples"


@pytest.fixture()
def engine(tmp_path):
    # TEST_DB_URL runs the suite against another database (CI uses Postgres); each test starts empty.
    url = os.environ.get("TEST_DB_URL")
    eng = db.init_engine(url or f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    if url:
        db.Base.metadata.drop_all(eng)
    db.create_all()
    yield eng
    eng.dispose()


@pytest.fixture()
def session(engine):
    s = db.SessionLocal()
    yield s
    s.close()


@pytest.fixture()
def client(engine):
    from app.main import app

    billing.set_mock_dataset(path=SAMPLES / "billing_invoices.json")
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def upload(client: TestClient, source: str, path: Path, key: str | None = None):
    headers = {"Idempotency-Key": key} if key else {}
    with path.open("rb") as fh:
        return client.post(f"/api/sources/{source}/uploads", files={"file": (path.name, fh.read())}, headers=headers)


def onboard(client: TestClient, source: str, path: Path | None = None) -> dict:
    """Ingest -> propose -> accept all -> approve -> execute. Returns the execute response."""
    r = upload(client, source, path) if path else client.post(f"/api/sources/{source}/pull")
    assert r.status_code in (200, 201), r.text
    run_id = r.json()["id"]
    spec = client.post(f"/api/runs/{run_id}/propose").json()
    decisions = [{"source_column": f["source_column"], "status": "accepted"} for f in spec["fields"]]
    assert client.patch(f"/api/mappings/{spec['id']}", json={"fields": decisions}).status_code == 200
    r = client.post(f"/api/mappings/{spec['id']}/approve", json={"approved_by": "test"})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/runs/{run_id}/execute")
    assert r.status_code == 200, r.text
    return r.json()
