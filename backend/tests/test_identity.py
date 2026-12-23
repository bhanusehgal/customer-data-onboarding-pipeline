from app.identity.resolver import IdentityResolver, normalize_id, platform_customer_id


def test_normalize_id():
    assert normalize_id("CUST-00123") == normalize_id("123") == normalize_id("C0123") == "123"
    assert platform_customer_id("CUST-00007") == platform_customer_id("7")


def test_resolution_tiers(session):
    r = IdentityResolver(session)
    acme = platform_customer_id("CUST-00001")
    r.register(acme, {"source_customer_id": "CUST-00001", "email": "billing@acme.com"}, "crm")
    globex = platform_customer_id("CUST-00002")
    r.register(globex, {"source_customer_id": "CUST-00002", "email": "ap@globex.com"}, "crm")

    assert r.resolve("1")[:2] == (acme, "id")
    assert r.resolve("billing@ACME.com")[:2] == (acme, "email")
    cid, tier, issue = r.resolve("jane.doe@acme.com")
    assert cid is None and issue.rule_id == "IDENTITY_DOMAIN_MATCH"
    assert issue.suggested_fix == {"action": "link_customer", "customer_id": acme, "confidence": "medium",
                                   "note": issue.suggested_fix["note"]}
    assert r.resolve("x@unknown.io")[2].rule_id == "REFERENTIAL_ORPHAN"
    assert r.resolve("999")[2].rule_id == "REFERENTIAL_ORPHAN"
    assert r.resolve("jane.doe@acme.com", override=acme)[:2] == (acme, "manual")


def test_shared_domain_is_ambiguous(session):
    r = IdentityResolver(session)
    r.register("cus_a", {"source_customer_id": "1", "email": "a@shared.com"}, "crm")
    r.register("cus_b", {"source_customer_id": "2", "email": "b@shared.com"}, "crm")
    assert r.resolve("c@shared.com")[2].rule_id == "AMBIGUOUS_CUSTOMER_MATCH"
