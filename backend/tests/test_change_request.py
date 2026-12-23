"""Change request CR-1: a 4th source (usage events, JSONL), a new canonical field
(customer.contract_tier) and a new business rule, delivered through config only."""
from conftest import SAMPLES, onboard, upload

CR = SAMPLES / "change_request"


def test_new_field_is_proposed_and_loaded(client):
    run = upload(client, "crm", CR / "crm_customers.csv").json()
    spec = client.post(f"/api/runs/{run['id']}/propose").json()
    tier = next(f for f in spec["fields"] if f["source_column"] == "Plan Tier")
    assert tier["target_field"] == "contract_tier" and tier["transform"]["name"] == "map_enum"


def test_usage_source_end_to_end_and_new_rule_fires(client):
    onboard(client, "crm", CR / "crm_customers.csv")
    onboard(client, "billing")
    usage = onboard(client, "usage", CR / "usage_events.jsonl")
    assert usage["loaded"] > 50
    rules = usage["exceptions_by_rule"]
    assert rules.get("USAGE_PLAN_ALLOWS_API", 0) >= 1      # starter-plan usage rejected
    assert rules.get("USAGE_QUANTITY_POSITIVE", 0) == 2    # negative quantities rejected
    customers = client.get("/api/canonical/customer", params={"limit": 200}).json()["items"]
    assert {c["data"]["contract_tier"] for c in customers} == {"starter", "growth", "enterprise"}
    event = client.get("/api/canonical/usage_event", params={"limit": 1}).json()["items"][0]
    assert event["customer_id"].startswith("cus_") and event["data"]["occurred_at"].endswith("Z")


def test_existing_sources_unaffected(client):
    # The original CRM export (no Plan Tier column) still onboards exactly as before.
    r = onboard(client, "crm", SAMPLES / "crm_customers.csv")
    assert r["loaded"] == 49 and r["quarantined"] == 14


def test_new_crm_column_is_non_blocking_drift(client):
    onboard(client, "crm", SAMPLES / "crm_customers.csv")
    run = upload(client, "crm", CR / "crm_customers.csv").json()
    assert run["drift"]["detected"] and not run["drift"]["blocking"]
    assert run["drift"]["added"] == ["Plan Tier"]
    # the approved v1 mapping can still run on the new export
    assert client.post(f"/api/runs/{run['id']}/execute").status_code == 200
