"""Evaluation harness: run every messy scenario end-to-end through the API and score it.

Metrics (definitions in docs/evaluation.md):
  mapping      accuracy, review rate, silent errors (wrong AND not flagged), transform checks
  validation   coverage of injected defects (exact rule / any exception on the row)
  correction   share of quarantined rows resolved by suggested fixes + reprocess
  onboarding   wall-clock time, human decisions, estimated reviewer minutes
  drift        detection of the drifted_v2 changes, and re-mapping accuracy afterwards

Usage:
  python eval/run_eval.py                         # heuristic mode, all scenarios (offline, free)
  python eval/run_eval.py --modes heuristic,hybrid # also call Claude (needs credentials; costs money)
  python eval/run_eval.py --scenarios baseline --quick
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO))
os.environ.setdefault("LOG_LEVEL", "ERROR")
os.environ.setdefault("LOG_JSON", "false")
os.environ.setdefault("HTTP_RETRY_MAX_WAIT", "0.01")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import db  # noqa: E402
from app.catalog import load_canonical_schema, load_sources  # noqa: E402
from app.mapping.heuristic import suggest_transform  # noqa: E402
from app.mock_api import billing as mock_billing  # noqa: E402
from app.models import ExceptionRecord, StagedRecord  # noqa: E402
from data.generator.generate import FILE_NAMES, generate, load_scenario  # noqa: E402

BUILD = REPO / "eval" / "build"
REPORTS = REPO / "eval" / "reports"

EXPECTED_RULES = {
    "missing_required": {"REQUIRED_MISSING"},
    "invalid_email": {"TYPE_INVALID"},
    "bad_date_format": {"TRANSFORM_FAILED"},
    "invalid_country": {"TRANSFORM_FAILED", "TYPE_INVALID"},
    "future_date": {"CUSTOMER_CREATED_NOT_IN_FUTURE"},
    "duplicate_exact": {"DUPLICATE_EXACT"},
    "duplicate_conflict": {"DUPLICATE_CONFLICT"},
    "orphan_reference": {"REFERENTIAL_ORPHAN", "AMBIGUOUS_CUSTOMER_MATCH"},
    "negative_amount": {"INVOICE_AMOUNT_NON_NEGATIVE"},
    "unparseable_amount": {"TRANSFORM_FAILED"},
    "invalid_currency": {"TYPE_INVALID"},
    "dates_swapped": {"INVOICE_DUE_AFTER_ISSUE", "TICKET_CLOSED_AFTER_OPENED"},
    "invalid_enum": {"TRANSFORM_FAILED"},
    "identity_domain_only": {"IDENTITY_DOMAIN_MATCH"},
    # change request CR-1
    "plan_violation": {"USAGE_PLAN_ALLOWS_API"},
    "negative_quantity": {"USAGE_QUANTITY_POSITIVE"},
}
# Assumptions for the reviewer-time estimate (stated in the report).
MIN_PER_MAPPING_DECISION = 1.0
MIN_PER_FIX_REVIEW = 0.25
MIN_PER_MANUAL_EXCEPTION = 3.0


def build_scenario(name: str) -> tuple[Path, dict[str, Any]]:
    out = BUILD / name
    gt = generate(name, out, out)
    return out, gt


def fresh_client(tmp: Path) -> TestClient:
    db.init_engine(f"sqlite:///{(tmp / 'eval.db').as_posix()}")
    db.create_all()
    from app.main import app

    return TestClient(app)


def ingest(client: TestClient, source: str, folder: Path) -> dict[str, Any]:
    if load_sources()[source].connector.type == "rest":
        mock_billing.set_mock_dataset(path=folder / FILE_NAMES[source])
        r = client.post(f"/api/sources/{source}/pull")
    else:
        path = folder / FILE_NAMES[source]
        r = client.post(f"/api/sources/{source}/uploads", files={"file": (path.name, path.read_bytes())})
    r.raise_for_status()
    return r.json()


def score_mapping(spec: dict[str, Any], truth: dict[str, str | None], expected_tf: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for f in spec["fields"]:
        col = f["source_column"]
        correct = f["target_field"] == truth.get(col)
        tf_ok = None
        if col in expected_tf and correct:
            exp = expected_tf[col]
            got = f.get("transform") or {}
            tf_ok = got.get("name") == exp["name"] and all(got.get("args", {}).get(k) == v for k, v in exp.get("args", {}).items())
        rows.append({"column": col, "proposed": f["target_field"], "truth": truth.get(col), "correct": correct,
                     "flagged": bool(f.get("needs_review")), "confidence": f.get("confidence"), "transform_ok": tf_ok})
    n = len(rows)
    wrong = [r for r in rows if not r["correct"]]
    tf = [r["transform_ok"] for r in rows if r["transform_ok"] is not None]
    return {
        "columns": n, "correct": n - len(wrong), "accuracy": round((n - len(wrong)) / n, 4) if n else None,
        "flagged": sum(r["flagged"] for r in rows), "wrong_flagged": sum(r["flagged"] for r in wrong),
        "silent_errors": sum(not r["flagged"] for r in wrong),
        "transform_checks": len(tf), "transform_correct": sum(tf),
        "details": rows,
    }


def simulated_review(client: TestClient, spec: dict[str, Any], truth: dict[str, str | None],
                     expected_tf: dict[str, Any], profile: dict[str, Any], entity_name: str) -> int:
    """A reviewer who knows the truth fixes every *flagged* field (one decision each), then maps any
    required field still missing. Unflagged mistakes slip through, as they would in real life."""
    entity = load_canonical_schema().entity(entity_name)
    cols = {c["name"]: c for c in profile["columns"]}
    updates, decisions = [], 0
    for f in spec["fields"]:
        col = f["source_column"]
        if not f.get("needs_review"):
            updates.append({"source_column": col, "status": "accepted"})
            continue
        decisions += 1
        target = truth.get(col)
        upd: dict[str, Any] = {"source_column": col, "status": "accepted", "target_field": target}
        if target:
            tf = expected_tf.get(col) or (f["transform"] if f["target_field"] == target and f.get("transform") else None)
            if tf is None:
                tf, _, _ = suggest_transform(entity.fields[target], cols[col])
            upd["transform"] = {"name": tf["name"], "args": tf.get("args", {})}
        updates.append(upd)
    # free targets taken by unflagged mistakes so the truth column can claim them
    claimed = {u.get("target_field") for u in updates if "target_field" in u and u.get("target_field")}
    for u, f in zip(updates, spec["fields"], strict=True):
        if "target_field" not in u and f["target_field"] in claimed:
            u["target_field"] = None
    r = client.patch(f"/api/mappings/{spec['id']}", json={"fields": updates})
    r.raise_for_status()
    spec = r.json()
    missing_required = [t["field"] for t in spec["unmapped_targets"] if t["required"]]
    if missing_required:
        fixes = []
        for field in missing_required:
            col = next((c for c, t in truth.items() if t == field), None)
            if col:
                decisions += 1
                tf, _, _ = suggest_transform(entity.fields[field], cols[col])
                fixes.append({"source_column": col, "status": "accepted", "target_field": field, "transform": tf})
        if fixes:
            client.patch(f"/api/mappings/{spec['id']}", json={"fields": fixes}).raise_for_status()
    return decisions


def validation_coverage(gt: dict[str, Any]) -> dict[str, Any]:
    with db.session_scope() as s:
        rows = s.execute(select(StagedRecord.source, StagedRecord.row_number, ExceptionRecord.rule_id)
                         .join(ExceptionRecord, ExceptionRecord.staged_record_id == StagedRecord.id)).all()
    by_row: dict[tuple[str, int], set[str]] = defaultdict(set)
    for src, row, rule in rows:
        by_row[(src, row)].add(rule)
    per_type: dict[str, Counter] = defaultdict(Counter)
    for d in gt["defects"]:
        rules = by_row.get((d["source"], d["row"]), set())
        exact = bool(rules & EXPECTED_RULES[d["defect_type"]])
        per_type[d["defect_type"]]["total"] += 1
        per_type[d["defect_type"]]["exact"] += exact
        per_type[d["defect_type"]]["any"] += bool(rules)
    total = sum(c["total"] for c in per_type.values())
    labelled_rows = {(d["source"], d["row"]) for d in gt["defects"]}
    unlabelled = Counter(r for (src, row), rules in by_row.items() if (src, row) not in labelled_rows for r in rules)
    return {
        "defects": total,
        "caught_exact_rule": sum(c["exact"] for c in per_type.values()),
        "caught_any": sum(c["any"] for c in per_type.values()),
        "coverage": round(sum(c["exact"] for c in per_type.values()) / total, 4) if total else None,
        "coverage_any": round(sum(c["any"] for c in per_type.values()) / total, 4) if total else None,
        "by_type": {k: dict(v) for k, v in sorted(per_type.items())},
        "exceptions_on_unlabelled_rows": dict(unlabelled),
    }


def quarantined_rows() -> int:
    with db.session_scope() as s:
        return len(s.scalars(select(StagedRecord.id).where(StagedRecord.status == "quarantined")).all())


def split_root_and_cascade() -> tuple[int, int]:
    """Quarantined rows whose only problem is a reference to a customer that is itself still
    quarantined are 'cascades': they clear on reprocess once the parent is fixed, so they
    cost no separate reviewer work."""
    from app.identity.resolver import normalize_id

    with db.session_scope() as s:
        quarantined = s.scalars(select(StagedRecord).where(StagedRecord.status == "quarantined")).all()
        parent_keys: set[str] = set()
        for r in quarantined:
            if r.entity == "customer" and r.candidate:
                if r.candidate.get("source_customer_id"):
                    parent_keys.add("id:" + (normalize_id(r.candidate["source_customer_id"]) or ""))
                email = (r.candidate.get("email") or "").lower()
                if "@" in email:
                    parent_keys.add("email:" + email)
                    parent_keys.add("domain:" + email.split("@", 1)[1])
        root = cascade = 0
        for r in quarantined:
            rules = {e.rule_id for e in s.scalars(select(ExceptionRecord).where(
                ExceptionRecord.staged_record_id == r.id, ExceptionRecord.status == "open",
                ExceptionRecord.severity == "error"))}
            ref = str((r.candidate or {}).get("customer_ref") or "").lower()
            keys = {"email:" + ref, "domain:" + ref.split("@", 1)[-1]} if "@" in ref else {"id:" + (normalize_id(ref) or "")}
            if r.entity != "customer" and rules == {"REFERENTIAL_ORPHAN"} and keys & parent_keys:
                cascade += 1
            else:
                root += 1
    return root, cascade


def correction_rounds(client: TestClient, max_rounds: int = 3) -> dict[str, Any]:
    q0 = quarantined_rows()
    applied_total, rounds = 0, 0
    for _ in range(max_rounds):
        items = client.get("/api/exceptions", params={"limit": 2000, "severity": "error"}).json()["items"]
        fixable = [e for e in items if e["fix_available"]]
        for e in fixable:
            if client.post(f"/api/exceptions/{e['id']}/apply-fix").status_code == 200:
                applied_total += 1
        before = quarantined_rows()
        client.post("/api/exceptions/reprocess", json={}).raise_for_status()
        rounds += 1
        if not fixable and quarantined_rows() == before:
            break
    q1 = quarantined_rows()
    root, cascade = split_root_and_cascade()
    remaining = client.get("/api/exceptions", params={"limit": 2000, "severity": "error"}).json()["items"]
    return {"quarantined_before": q0, "quarantined_after": q1, "fixes_applied": applied_total, "rounds": rounds,
            "correction_rate": round((q0 - q1) / q0, 4) if q0 else None,
            "manual_root_rows": root, "cascaded_rows": cascade,
            "remaining_by_rule": dict(Counter(e["rule_id"] for e in remaining))}


def run_scenario(name: str, mode: str) -> dict[str, Any]:
    folder, gt = build_scenario(name)
    sc = load_scenario(name)
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, fresh_client(Path(tmp)) as client:
        mapping: dict[str, Any] = {}
        decisions, llm_usage = 0, []
        execs = {}
        for source in [s for s in load_sources() if s in sc["sources"]]:
            entity = load_sources()[source].entity
            run = ingest(client, source, folder)
            spec = client.post(f"/api/runs/{run['id']}/propose", json={"mode": mode}).json()
            proposal_meta = client.get(f"/api/runs/{run['id']}").json()["summary"].get("proposal", {})
            if proposal_meta.get("llm"):
                llm_usage.append(proposal_meta["llm"])
            mapping[source] = {**score_mapping(spec, gt["mappings"][source], gt["expected_transforms"].get(source, {})),
                               "mapper_mode": spec["mapper_mode"], "fallback_reason": proposal_meta.get("fallback_reason")}
            profile = client.get(f"/api/runs/{run['id']}/profile").json()
            decisions += simulated_review(client, spec, gt["mappings"][source],
                                          gt["expected_transforms"].get(source, {}), profile, entity)
            r = client.post(f"/api/mappings/{spec['id']}/approve", json={"approved_by": "eval-reviewer", "force": True})
            r.raise_for_status()
            ex = client.post(f"/api/runs/{run['id']}/execute")
            ex.raise_for_status()
            execs[source] = {k: ex.json()[k] for k in ("records", "loaded", "quarantined", "exception_rate")}
        time_to_first_load = time.perf_counter() - started
        coverage = validation_coverage(gt)
        correction = correction_rounds(client)
        coverage_after = validation_coverage(gt)
        coverage["after_reprocess"] = {k: coverage_after[k] for k in ("caught_exact_rule", "coverage", "coverage_any")}
        stats = client.get("/api/stats").json()
    elapsed = time.perf_counter() - started
    manual_left = correction["manual_root_rows"]
    est_minutes = (decisions * MIN_PER_MAPPING_DECISION + correction["fixes_applied"] * MIN_PER_FIX_REVIEW
                   + manual_left * MIN_PER_MANUAL_EXCEPTION)
    totals = {k: sum(m[k] for m in mapping.values()) for k in ("columns", "correct", "flagged", "silent_errors",
                                                               "wrong_flagged", "transform_checks", "transform_correct")}
    totals["accuracy"] = round(totals["correct"] / totals["columns"], 4)
    return {
        "scenario": name, "mode": mode, "description": gt["description"],
        "mapping": {"total": totals, "by_source": mapping},
        "execution": execs, "validation": coverage, "correction": correction,
        "onboarding": {"wall_clock_s": round(elapsed, 2), "time_to_first_load_s": round(time_to_first_load, 2),
                       "mapping_decisions": decisions, "fixes_reviewed": correction["fixes_applied"],
                       "manual_exceptions_left": manual_left, "est_reviewer_minutes": round(est_minutes, 1)},
        "loaded": stats, "llm": llm_usage,
    }


def run_drift(mode: str) -> dict[str, Any]:
    base_folder, base_gt = build_scenario("baseline")
    folder, gt = build_scenario("drifted_v2")
    expected = gt["expected_drift"]["crm"]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, fresh_client(Path(tmp)) as client:
        run = ingest(client, "crm", base_folder)
        spec = client.post(f"/api/runs/{run['id']}/propose", json={"mode": mode}).json()
        profile = client.get(f"/api/runs/{run['id']}/profile").json()
        simulated_review(client, spec, base_gt["mappings"]["crm"], {}, profile, "customer")
        client.post(f"/api/mappings/{spec['id']}/approve", json={"approved_by": "eval", "force": True}).raise_for_status()
        client.post(f"/api/runs/{run['id']}/execute").raise_for_status()

        t0 = time.perf_counter()
        drifted = ingest(client, "crm", folder)
        report = drifted["drift"]
        blocked = client.post(f"/api/runs/{drifted['id']}/execute").status_code == 409
        got = {
            "renamed": [[r["from"], r["to"]] for r in report.get("renamed", [])],
            "removed": report.get("removed", []), "type_changed": [t["column"] for t in report.get("type_changed", [])],
            "added": report.get("added", []),
        }
        checks = {k: sorted(map(str, got[k])) == sorted(map(str, expected[k])) for k in ("renamed", "removed", "type_changed", "added")}
        checks["blocking"] = report.get("blocking") == expected["blocking"]
        checks["execution_blocked"] = blocked
        spec2 = client.post(f"/api/runs/{drifted['id']}/propose", json={"mode": mode}).json()
        remap = score_mapping(spec2, gt["mappings"]["crm"], {})
        profile2 = client.get(f"/api/runs/{drifted['id']}/profile").json()
        decisions = simulated_review(client, spec2, gt["mappings"]["crm"], {}, profile2, "customer")
        approve = client.post(f"/api/mappings/{spec2['id']}/approve", json={"approved_by": "eval", "force": True})
        recovered = approve.status_code == 200
        result = client.post(f"/api/runs/{drifted['id']}/execute")
        recovery_s = time.perf_counter() - t0
    return {
        "scenario": "drifted_v2", "mode": mode, "expected": expected, "detected": got,
        "checks": checks, "detection_score": round(sum(checks.values()) / len(checks), 4),
        "impacted_fields": report.get("impacted_fields", []),
        "remap": {k: remap[k] for k in ("columns", "correct", "accuracy", "flagged", "silent_errors")},
        "recovery": {"decisions": decisions, "approved_v2": recovered, "executed": result.status_code == 200,
                     "note": "country is no longer delivered: v2 can only run with country unmapped (forced approval); "
                             "affected records go to the exception queue until the customer restores the column",
                     "seconds": round(recovery_s, 2)},
    }


def to_markdown(report: dict[str, Any]) -> str:
    lines = [f"# Evaluation report - {report['generated_at'][:19]}Z", "",
             f"Modes: {', '.join(report['modes'])}" + (f" (model: {report['model']})" if report.get("model") else "")
             + ". Scenarios generated with fixed seeds (see eval/scenarios).", "",
             "## Summary", "",
             "| Scenario | Mode | Mapping accuracy | Flagged for review | Silent errors | Validation coverage | "
             "Coverage after reprocess | Correction rate | Left: manual / cascade | Decisions | Est. reviewer min | Wall clock (s) |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in report["scenarios"]:
        m, v, c, o = r["mapping"]["total"], r["validation"], r["correction"], r["onboarding"]
        lines.append(f"| {r['scenario']} | {r['mode']} | {m['accuracy']:.1%} ({m['correct']}/{m['columns']}) | "
                     f"{m['flagged']} | {m['silent_errors']} | {v['coverage']:.1%} ({v['caught_exact_rule']}/{v['defects']}) | "
                     f"{v['after_reprocess']['coverage']:.1%} | {(c['correction_rate'] or 0):.1%} | "
                     f"{c['manual_root_rows']} / {c['cascaded_rows']} | {o['mapping_decisions']} | {o['est_reviewer_minutes']} | {o['wall_clock_s']} |")
    lines += ["", "## Drift detection (drifted_v2 vs baseline mapping)", ""]
    for d in report["drift"]:
        lines.append(f"- **{d['mode']}**: detection score {d['detection_score']:.0%} "
                     f"({', '.join(k for k, ok in d['checks'].items() if ok)} correct"
                     + (f"; missed: {', '.join(k for k, ok in d['checks'].items() if not ok)}" if not all(d['checks'].values()) else "")
                     + f"). Re-mapping accuracy {d['remap']['accuracy']:.0%}, {d['recovery']['decisions']} decisions, "
                       f"recovered in {d['recovery']['seconds']} s.")
    lines += ["", "## Validation coverage by defect type", "", "| Scenario | Mode | " +
              " | ".join(sorted(EXPECTED_RULES)) + " |", "|---|---|" + "---|" * len(EXPECTED_RULES)]
    for r in report["scenarios"]:
        bt = r["validation"]["by_type"]
        cells = [f"{bt[k]['exact']}/{bt[k]['total']}" if k in bt else "-" for k in sorted(EXPECTED_RULES)]
        lines.append(f"| {r['scenario']} | {r['mode']} | " + " | ".join(cells) + " |")
    lines += ["", "## Mapping mistakes", ""]
    for r in report["scenarios"]:
        bad = [(src, d) for src, m in r["mapping"]["by_source"].items() for d in m["details"] if not d["correct"]]
        if bad:
            lines.append(f"**{r['scenario']} / {r['mode']}**")
            for src, d in bad:
                lines.append(f"- {src}: `{d['column']}` -> {d['proposed']} (truth {d['truth']}), "
                             f"{'flagged' if d['flagged'] else '**not flagged**'}, confidence {d['confidence']}")
            lines.append("")
    llm = [u for r in report["scenarios"] for u in r["llm"]]
    if llm:
        lines += ["## Model usage", "", f"- calls: {len(llm)} ({sum(u.get('cached', False) for u in llm)} cached)",
                  f"- tokens: {sum(u.get('input_tokens', 0) for u in llm)} in / {sum(u.get('output_tokens', 0) for u in llm)} out",
                  f"- estimated cost: ${sum(u.get('est_cost_usd', 0) for u in llm if not u.get('cached')):.2f}", ""]
    lines += ["## Assumptions", "",
              f"- Simulated reviewer fixes every flagged mapping ({MIN_PER_MAPPING_DECISION:g} min each) and maps missing "
              "required fields; unflagged mistakes go through unnoticed.",
              f"- Accepting a suggested fix costs {MIN_PER_FIX_REVIEW:g} min; each record still quarantined after fixes "
              f"costs {MIN_PER_MANUAL_EXCEPTION:g} min of manual work, except cascades (rows that only reference a customer "
              "who is still quarantined), which clear on reprocess once the customer is fixed.",
              "- Validation coverage counts a defect as caught only if the expected rule fired on that exact row. "
              "'First pass' is measured right after loading; some defects (e.g. a ticket from a colleague's address) "
              "first surface as REFERENTIAL_ORPHAN because their customer is itself quarantined, and show their own "
              "rule once the customer is fixed ('after reprocess')."]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modes", default="heuristic", help="comma list of heuristic,llm,hybrid")
    ap.add_argument("--scenarios", default="baseline,abbreviated,non_english,ambiguous,change_request")
    ap.add_argument("--no-drift", action="store_true")
    ap.add_argument("--quick", action="store_true", help="single scenario smoke run (CI)")
    ap.add_argument("--archive", action="store_true", help="also keep a timestamped copy of the report")
    ap.add_argument("--name", default="latest", help="report file name in eval/reports (default: latest)")
    args = ap.parse_args()
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    scenarios = ["baseline"] if args.quick else [s.strip() for s in args.scenarios.split(",") if s.strip()]

    from app.mapping.llm import model_id

    report: dict[str, Any] = {"generated_at": datetime.now(UTC).isoformat(), "modes": modes, "scenarios": [], "drift": [],
                              "model": model_id() if any(m != "heuristic" for m in modes) else None}
    for mode in modes:
        for name in scenarios:
            print(f"[{mode}] {name} ...", flush=True)
            r = run_scenario(name, mode)
            m = r["mapping"]["total"]
            print(f"    mapping {m['accuracy']:.1%} (silent errors {m['silent_errors']}), coverage "
                  f"{r['validation']['coverage']:.1%}, correction {r['correction']['correction_rate']:.1%}, "
                  f"{r['onboarding']['wall_clock_s']} s", flush=True)
            for src, p in r["mapping"]["by_source"].items():
                if p.get("fallback_reason"):
                    print(f"    ! {src}: model not used ({p['fallback_reason']})", flush=True)
            report["scenarios"].append(r)
        if not args.no_drift and not args.quick:
            print(f"[{mode}] drift ...", flush=True)
            d = run_drift(mode)
            print(f"    detection {d['detection_score']:.0%}, re-map accuracy {d['remap']['accuracy']:.0%}", flush=True)
            report["drift"].append(d)

    REPORTS.mkdir(parents=True, exist_ok=True)
    if not args.quick:
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        (REPORTS / f"{args.name}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        (REPORTS / f"{args.name}.md").write_text(to_markdown(report), encoding="utf-8")
        if args.archive:
            (REPORTS / f"{stamp}-{'-'.join(modes)}.md").write_text(to_markdown(report), encoding="utf-8")
        print(f"report -> {REPORTS / (args.name + '.md')}")
    else:
        ok = all(r["validation"]["coverage"] >= 0.9 and r["mapping"]["total"]["accuracy"] >= 0.9 for r in report["scenarios"])
        print("smoke OK" if ok else "smoke FAILED")
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
