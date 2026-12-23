from conftest import SAMPLES, upload


def _propose(client):
    run = upload(client, "crm", SAMPLES / "crm_customers.csv").json()
    return run, client.post(f"/api/runs/{run['id']}/propose").json()


def test_cannot_execute_draft_or_approve_with_missing_required(client):
    run, spec = _propose(client)
    assert spec["status"] == "draft" and spec["version"] == 1
    assert client.post(f"/api/runs/{run['id']}/execute").status_code == 409  # no approved mapping
    # reject the email mapping -> a required field is unmapped -> approval refused
    email_col = next(f["source_column"] for f in spec["fields"] if f["target_field"] == "email")
    client.patch(f"/api/mappings/{spec['id']}", json={"fields": [{"source_column": email_col, "status": "rejected"}]})
    r = client.post(f"/api/mappings/{spec['id']}/approve", json={"approved_by": "t"})
    assert r.status_code == 422 and any("email" in p for p in r.json()["details"])


def test_approved_is_immutable_and_versions_diff(client):
    run, spec = _propose(client)
    client.patch(f"/api/mappings/{spec['id']}", json={"fields": [
        {"source_column": f["source_column"], "status": "accepted"} for f in spec["fields"]]})
    assert client.post(f"/api/mappings/{spec['id']}/approve", json={"approved_by": "alice"}).status_code == 200
    r = client.patch(f"/api/mappings/{spec['id']}", json={"fields": [{"source_column": "Notes", "status": "rejected"}]})
    assert r.status_code == 409

    spec2 = client.post(f"/api/runs/{run['id']}/propose").json()
    assert spec2["version"] == 2 and spec2["parent_id"] == spec["id"]
    created = next(f for f in spec2["fields"] if f["target_field"] == "created_at")
    client.patch(f"/api/mappings/{spec2['id']}", json={"fields": [
        {"source_column": created["source_column"], "status": "accepted",
         "transform": {"name": "parse_date", "args": {"formats": ["%m/%d/%Y", "%d.%m.%Y"]}}}]})
    d = client.get(f"/api/mappings/{spec2['id']}/diff").json()
    assert d["from_version"] == 1 and d["to_version"] == 2
    assert d["changed"][0]["source_column"] == created["source_column"]


def test_invalid_transform_rejected(client):
    _, spec = _propose(client)
    col = spec["fields"][0]["source_column"]
    r = client.patch(f"/api/mappings/{spec['id']}", json={"fields": [
        {"source_column": col, "transform": {"name": "exec", "args": {}}}]})
    assert r.status_code == 422


def test_duplicate_targets_rejected(client):
    _, spec = _propose(client)
    a, b = spec["fields"][0]["source_column"], spec["fields"][1]["source_column"]
    r = client.patch(f"/api/mappings/{spec['id']}", json={"fields": [
        {"source_column": a, "target_field": "email"}, {"source_column": b, "target_field": "email"}]})
    assert r.status_code == 422


def test_force_approval_is_recorded(client):
    _, spec = _propose(client)
    r = client.post(f"/api/mappings/{spec['id']}/approve", json={"approved_by": "lead", "force": True})
    assert r.status_code == 200
    assert "Force-approved by lead" in r.json()["notes"]
