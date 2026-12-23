from conftest import SAMPLES, upload


def test_same_key_same_request_replays(client):
    r1 = upload(client, "crm", SAMPLES / "crm_customers.csv", key="k-1")
    r2 = upload(client, "crm", SAMPLES / "crm_customers.csv", key="k-1")
    assert r1.status_code == 201 and r2.status_code == 201
    assert r2.headers.get("idempotent-replayed") == "true"
    assert r1.json()["id"] == r2.json()["id"]
    assert len(client.get("/api/runs").json()) == 1


def test_same_key_different_request_conflicts(client):
    upload(client, "crm", SAMPLES / "crm_customers.csv", key="k-2")
    r = upload(client, "support", SAMPLES / "support_tickets.xlsx", key="k-2")
    assert r.status_code == 409


def test_content_dedup_without_key(client):
    r1 = upload(client, "crm", SAMPLES / "crm_customers.csv")
    r2 = upload(client, "crm", SAMPLES / "crm_customers.csv")
    assert r1.status_code == 201 and r2.status_code == 200 and r2.json()["deduplicated"] is True
    assert r1.json()["id"] == r2.json()["id"]


def test_execute_retry_with_key_does_not_duplicate(client):
    run = upload(client, "crm", SAMPLES / "crm_customers.csv").json()
    spec = client.post(f"/api/runs/{run['id']}/propose").json()
    client.post(f"/api/mappings/{spec['id']}/approve", json={"approved_by": "t", "force": True})
    a = client.post(f"/api/runs/{run['id']}/execute", headers={"Idempotency-Key": "exec-1"})
    b = client.post(f"/api/runs/{run['id']}/execute", headers={"Idempotency-Key": "exec-1"})
    assert a.json() == b.json() and b.headers.get("idempotent-replayed") == "true"
    assert client.get("/api/stats").json()["customer"] == a.json()["loaded"]
