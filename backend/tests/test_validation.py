import pytest

from app.catalog import BusinessRuleDef, load_canonical_schema
from app.validation.expressions import ExpressionError, compile_expr, evaluate
from app.validation.rules import (
    check_business,
    check_duplicate,
    check_required,
    check_type,
    check_types,
    compile_rules,
)

schema = load_canonical_schema()
INV = schema.entity("invoice")
CUS = schema.entity("customer")


def test_expressions_are_sandboxed():
    tree = compile_expr("a >= b and status in ['paid', 'open'] and c is not None")
    assert evaluate(tree, {"a": 2, "b": 1, "status": "paid", "c": 0})
    for bad in ["__import__('os')", "a.__class__", "x[0]", "(lambda: 1)()", "open('f')"]:
        with pytest.raises(ExpressionError):
            evaluate(compile_expr(bad), {"a": 1, "x": [1]})


def test_required_and_types():
    cand = {"invoice_id": "INV-1", "customer_ref": "1", "amount_cents": "12", "currency": "DOLLARS",
            "issued_at": None, "due_at": None, "status": "paid"}
    req = check_required(cand, INV, set())
    assert [i.field for i in req] == ["issued_at"]
    types = {i.field: i for i in check_types(cand, INV, set())}
    assert set(types) == {"amount_cents", "currency"}
    assert types["currency"].suggested_fix == {"action": "set", "field": "currency", "value": "USD",
                                                "confidence": "medium", "note": "'DOLLARS' usually means USD; confirm against the invoice"}


def test_email_fix_suggestion():
    issue = check_type("email", CUS.fields["email"], "billing at acme.com")
    assert issue.suggested_fix["value"] == "billing@acme.com"


def test_duplicates():
    a = {"source_customer_id": "C1", "legal_name": "Acme"}
    assert check_duplicate(dict(a), a, 3, "C1").rule_id == "DUPLICATE_EXACT"
    conflict = check_duplicate({**a, "legal_name": "Acme (old)"}, a, 3, "C1")
    assert conflict.rule_id == "DUPLICATE_CONFLICT" and conflict.context["conflicting_fields"] == ["legal_name"]


def test_business_rules_with_swap_fix():
    rules = compile_rules([BusinessRuleDef(id="DUE", entity="invoice", description="due after issue",
                                           when="due_at is not None and issued_at is not None",
                                           check="due_at >= issued_at", fix={"swap": ["issued_at", "due_at"]})])["invoice"]
    bad = {"issued_at": "2024-03-01T00:00:00Z", "due_at": "2024-02-01T00:00:00Z"}
    issues = check_business(bad, INV, rules, {})
    assert issues[0].rule_id == "DUE" and issues[0].suggested_fix["action"] == "swap"
    assert check_business({"issued_at": "2024-01-01T00:00:00Z", "due_at": None}, INV, rules, {}) == []


def test_shipped_rules_compile():
    from app.catalog import load_business_rules

    compiled = compile_rules(load_business_rules())
    assert {"invoice", "support_ticket", "customer"} <= set(compiled)


def test_every_configured_rule_compiles_and_targets_a_real_entity():
    from app.catalog import load_business_rules

    rules = load_business_rules()
    compiled = compile_rules(rules)
    entities = load_canonical_schema().entities
    assert sum(len(v) for v in compiled.values()) == len(rules)
    assert set(compiled) <= set(entities)
