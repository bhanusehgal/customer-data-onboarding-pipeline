"""The model path, tested without network: a fake proposal goes through validation and merging."""
from conftest import SAMPLES

from app.catalog import load_canonical_schema
from app.connectors.registry import parse_file
from app.mapping import heuristic
from app.mapping.llm import LlmColumnMapping, LlmMappingProposal, masked_profile
from app.mapping.merge import llm_fields, merge
from app.profiling.profiler import profile_records

ENTITY = load_canonical_schema().entity("invoice")
PROFILE = profile_records(parse_file("b.json", (SAMPLES / "billing_invoices.json").read_bytes()))


def m(col, target, name=None, args="{}", conf=0.9):
    return LlmColumnMapping(source_column=col, target_field=target, transform_name=name, transform_args_json=args,
                            confidence=conf, rationale=f"{col} looks like {target}", alternatives=[])


def test_masking_hides_pii():
    crm = profile_records(parse_file("c.csv", (SAMPLES / "crm_customers.csv").read_bytes()))
    masked = {c["column"]: c for c in masked_profile(crm)}
    assert all("@" in s and "billing" not in s for s in masked["E-mail Addr"]["samples"])
    assert masked["Acct Status"]["samples_masked"] is False  # categorical values are kept


def test_invalid_model_output_is_contained():
    proposal = LlmMappingProposal(questions_for_customer=[], mappings=[
        m("id", "invoice_id", "trim"),
        m("amt", "amount_cents", "rm -rf", "{}"),            # not in whitelist
        m("ccy", "currency_code_x", "currency_code"),         # unknown field
        m("inv_dt", "issued_at", "parse_epoch", '{"unit": "s"}'),
        m("due", "issued_at", "parse_date", '{"formats": ["iso"]}', conf=0.6),  # duplicate target
    ])
    fields = llm_fields(proposal, PROFILE, ENTITY, 0.75)
    assert fields["amt"]["transform"]["name"] == "to_cents" and fields["amt"]["needs_review"]
    assert fields["ccy"]["target_field"] is None and fields["ccy"]["needs_review"]
    assert fields["due"]["target_field"] is None and fields["due"]["needs_review"]


def test_disagreement_is_always_flagged():
    h = heuristic.propose(PROFILE, ENTITY)
    proposal = LlmMappingProposal(questions_for_customer=[], mappings=[
        m(f["source_column"], f["target_field"], (f["transform"] or {}).get("name"),
          __import__("json").dumps((f["transform"] or {}).get("args", {})), 0.95)
        for f in h if f["source_column"] != "due"] + [m("due", "issued_at", "parse_date", '{"formats":["iso"]}', 0.99)])
    merged = {f["source_column"]: f for f in merge(h, llm_fields(proposal, PROFILE, ENTITY, 0.75), 0.75)}
    assert merged["due"]["needs_review"] and merged["due"]["confidence"] <= 0.7
    assert merged["ccy"]["proposer"] == "hybrid" and not merged["ccy"]["needs_review"]


def test_service_falls_back_without_credentials(session, monkeypatch):
    from app.mapping import service
    from app.mapping.llm import LlmUnavailable

    def boom(*a, **k):
        raise LlmUnavailable("no credentials")

    monkeypatch.setattr(service, "call_model", boom)
    fields, meta = service.propose_mapping(session, "billing", ENTITY, PROFILE, "fp", mode="hybrid")
    assert meta["mode"] == "heuristic" and meta["fallback_reason"] == "no credentials"
    assert len(fields) == len(PROFILE["columns"])
