from conftest import REPO, SAMPLES, onboard, upload

from app.catalog import load_canonical_schema
from app.drift.detector import detect_drift


def test_detect_drift_unit():
    old = [["Created", "datetime", "dense"], ["Ctry", "string", "dense"], ["E-mail Addr", "email", "dense"]]
    new = [["Created", "epoch", "dense"], ["Email Address", "email", "dense"], ["Plan Tier", "string", "dense"]]
    fields = [{"source_column": "Created", "target_field": "created_at", "transform": {"name": "parse_date"}},
              {"source_column": "Ctry", "target_field": "country"},
              {"source_column": "E-mail Addr", "target_field": "email"}]
    rep = detect_drift(old, new, fields, load_canonical_schema().entity("customer"))
    assert rep["renamed"][0]["from"] == "E-mail Addr" and rep["renamed"][0]["to"] == "Email Address"
    assert rep["removed"] == ["Ctry"] and rep["added"] == ["Plan Tier"]
    assert rep["type_changed"] == [{"column": "Created", "from": "datetime", "to": "epoch"}]
    assert rep["blocking"] is True
    assert {i["change"] for i in rep["impacted_fields"]} == {"renamed", "removed", "type_changed"}


def test_drift_blocks_execution_until_new_mapping(client):
    onboard(client, "crm", SAMPLES / "crm_customers.csv")
    r = upload(client, "crm", SAMPLES / "drifted_v2" / "crm_customers.csv")
    run = r.json()
    assert run["drift"]["detected"] and run["drift"]["blocking"]
    blocked = client.post(f"/api/runs/{run['id']}/execute")
    assert blocked.status_code == 409 and blocked.json()["details"]["blocking"]
    assert client.get(f"/api/runs/{run['id']}").json()["status"] == "blocked_drift"
    alerts = {a["kind"] for a in client.get("/api/alerts").json()}
    assert "drift_blocking" in alerts
    # The drift report explains what broke
    drift = client.get("/api/drift/crm").json()["latest"]
    assert any(i["target_field"] == "country" and i["change"] == "removed" for i in drift["impacted_fields"])
    assert REPO  # silence unused import
