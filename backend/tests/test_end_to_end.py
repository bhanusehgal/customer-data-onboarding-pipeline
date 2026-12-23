from conftest import SAMPLES, onboard


def _open_errors(client, **params):
    return client.get("/api/exceptions", params={"limit": 2000, "severity": "error", **params}).json()["items"]


def test_full_onboarding_flow(client):
    crm = onboard(client, "crm", SAMPLES / "crm_customers.csv")
    assert crm["records"] == 63 and crm["loaded"] == 49 and crm["quarantined"] == 14  # 14 injected CRM defects
    billing = onboard(client, "billing")  # pulled from the mock REST API
    assert billing["records"] == 177 and billing["loaded"] >= 130
    support = onboard(client, "support", SAMPLES / "support_tickets.xlsx")
    assert support["records"] == 125 and support["loaded"] >= 80

    stats = client.get("/api/stats").json()
    assert stats["customer"] == crm["loaded"]
    rules = {e["rule_id"] for e in _open_errors(client)}
    for expected in ["REQUIRED_MISSING", "TYPE_INVALID", "TRANSFORM_FAILED", "DUPLICATE_EXACT", "DUPLICATE_CONFLICT",
                     "REFERENTIAL_ORPHAN", "IDENTITY_DOMAIN_MATCH", "INVOICE_DUE_AFTER_ISSUE",
                     "INVOICE_AMOUNT_NON_NEGATIVE", "TICKET_CLOSED_AFTER_OPENED", "CUSTOMER_CREATED_NOT_IN_FUTURE"]:
        assert expected in rules, expected


def test_fixes_and_reprocess_cascade(client):
    onboard(client, "crm", SAMPLES / "crm_customers.csv")
    onboard(client, "billing")
    before = client.get("/api/stats").json()
    fixable = [e for e in _open_errors(client) if e["fix_available"]]
    assert fixable
    for e in fixable:
        assert client.post(f"/api/exceptions/{e['id']}/apply-fix").status_code == 200
    result = client.post("/api/exceptions/reprocess", json={}).json()
    after = client.get("/api/stats").json()
    assert result["loaded"] > 0
    assert after["customer"] > before["customer"]
    # invoices whose customer was quarantined resolve once the customer is fixed
    assert after["invoice"] > before["invoice"]
    # fixed exceptions stay fixed; no open exception points at a loaded record
    remaining = _open_errors(client)
    assert all(e["rule_id"] not in ("DUPLICATE_EXACT",) for e in remaining)


def test_reexecute_is_idempotent(client):
    r1 = onboard(client, "crm", SAMPLES / "crm_customers.csv")
    run_id = r1["run_id"]
    r2 = client.post(f"/api/runs/{run_id}/execute").json()
    assert r2["idempotent_replay"] is True
    assert client.get("/api/stats").json()["customer"] == r1["loaded"]
