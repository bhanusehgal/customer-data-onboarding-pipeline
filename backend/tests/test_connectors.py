from conftest import SAMPLES

from app.config import get_settings
from app.connectors.registry import parse_file


def test_xlsx_banner_row_detected():
    recs = parse_file("t.xlsx", (SAMPLES / "support_tickets.xlsx").read_bytes())
    assert "Ticket No" in recs[0] and "Requester Email" in recs[0]


def test_json_flattened():
    recs = parse_file("b.json", (SAMPLES / "billing_invoices.json").read_bytes())
    assert "customer.ref" in recs[0]


def test_rest_pull_retries_through_500_and_429(client, monkeypatch):
    monkeypatch.setenv("MOCK_API_FAIL_EVERY", "2")
    get_settings.cache_clear()
    r = client.post("/api/sources/billing/pull")
    assert r.status_code == 201, r.text
    stats = r.json()["summary"]["connector"]
    assert stats["retries"] >= 2 and stats["pages"] == 4 and r.json()["record_count"] == 177
    monkeypatch.delenv("MOCK_API_FAIL_EVERY")
    get_settings.cache_clear()


def test_rest_pull_gives_up_and_alerts(client, monkeypatch):
    monkeypatch.setenv("MOCK_API_FAIL_EVERY", "1")
    get_settings.cache_clear()
    r = client.post("/api/sources/billing/pull")
    assert r.status_code == 502
    assert any(a["kind"] == "connector_retry_exhausted" for a in client.get("/api/alerts").json())
    monkeypatch.delenv("MOCK_API_FAIL_EVERY")
    get_settings.cache_clear()
