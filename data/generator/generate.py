"""Seeded generator for intentionally messy multi-system customer data.

For each scenario (eval/scenarios/*.yaml) it renders the same underlying "truth"
(customers, invoices, tickets) into three source shapes, injects labelled defects,
and writes:

  <out>/crm_customers.csv | billing_invoices.json | support_tickets.xlsx
  <ground_truth>/<scenario>.json  -> true column mappings + every injected defect

Usage:
  python data/generator/generate.py                      # baseline -> data/samples
  python data/generator/generate.py --scenario all --out build/scenarios
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
SCENARIO_DIR = REPO / "eval" / "scenarios"

FILE_NAMES = {"crm": "crm_customers.csv", "billing": "billing_invoices.json", "support": "support_tickets.xlsx",
              "usage": "usage_events.jsonl"}

PREFIXES = ["Acme", "Globex", "Initech", "Umbrella", "Stark", "Wayne", "Hooli", "Vandelay", "Soylent", "Tyrell",
            "Cyberdyne", "Wonka", "Gringotts", "Monarch", "Oscorp", "Pied Piper", "Aperture", "Black Mesa",
            "Nakatomi", "Massive Dynamic", "Blue Sun", "Virtucon", "Duff", "Gekko", "Prestige", "Sterling",
            "Bluth", "Dunder", "Krusty", "Ollivander"]
SUFFIXES = ["Inc", "LLC", "GmbH", "Ltd", "Holdings", "Group", "Corp", "SA", "BV", "Partners"]
INDUSTRIES = ["Fintech", "Retail", "Healthcare", "Logistics", "SaaS", "Manufacturing", "Insurance", "Energy"]
COUNTRIES = [("US", "United States", "U.S."), ("GB", "United Kingdom", "UK"), ("DE", "Germany", "Deutschland"),
             ("FR", "France", "France"), ("ES", "Spain", "España"), ("NL", "Netherlands", "Holland"),
             ("CA", "Canada", "Canada"), ("AU", "Australia", "Australia"), ("IN", "India", "India"),
             ("SG", "Singapore", "Singapore")]
CURRENCY_BY_COUNTRY = {"US": "USD", "GB": "GBP", "DE": "EUR", "FR": "EUR", "ES": "EUR", "NL": "EUR",
                       "CA": "CAD", "AU": "AUD", "IN": "INR", "SG": "SGD"}
FIRST = ["jane", "omar", "li", "sofia", "raj", "anna", "tom", "maria", "kenji", "fatima", "lucas", "chloe"]
LAST = ["doe", "haddad", "wei", "rossi", "patel", "berg", "nguyen", "garcia", "sato", "khan", "silva", "martin"]
CATEGORIES = ["Billing", "Login", "API", "Data export", "Feature request", "Bug", "Onboarding"]
NOTES = ["", "", "renewal Q3", "VIP", "call before invoicing", "", "migrated 2022", "see SF case"]

STATUS_STYLES = {
    "words": {"active": "Active", "churned": "Churned", "prospect": "Prospect"},
    "letters": {"active": "A", "churned": "C", "prospect": "P"},
}
INVOICE_STATUS = {"paid": ["PAID", "paid", "Settled"], "open": ["Outstanding", "OPEN"], "void": ["void"],
                  "overdue": ["Past Due", "overdue"]}
PRIORITY_STYLES = {
    "mixed": {"low": ["Low", "low"], "medium": ["Normal", "Medium"], "high": ["High", "P2"], "urgent": ["urgent", "P1"]},
    "p_scale": {"low": ["P4"], "medium": ["P3"], "high": ["P2"], "urgent": ["P1"]},
    "words": {"low": ["low"], "medium": ["medium"], "high": ["high"], "urgent": ["urgent"]},
}
TICKET_STATUS = {"open": ["Open", "New"], "pending": ["Pending", "On hold"], "solved": ["Solved"], "closed": ["Closed"]}


@dataclass
class Truth:
    customers: list[dict[str, Any]] = field(default_factory=list)
    invoices: list[dict[str, Any]] = field(default_factory=list)
    tickets: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Defect:
    source: str
    row: int  # 1-based position of the record in the delivered data
    defect_type: str
    field: str | None
    detail: str = ""


def load_scenario(name: str) -> dict[str, Any]:
    with (SCENARIO_DIR / f"{name}.yaml").open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def all_scenarios() -> list[str]:
    return sorted(p.stem for p in SCENARIO_DIR.glob("*.yaml"))


# --------------------------------------------------------------------------- truth
def build_truth(rng: random.Random, n_customers: int = 60) -> Truth:
    t = Truth()
    used_names: set[str] = set()
    base = datetime(2019, 1, 1, tzinfo=UTC)
    for n in range(1, n_customers + 1):
        while True:
            name = f"{rng.choice(PREFIXES)} {rng.choice(SUFFIXES)}"
            if name not in used_names:
                used_names.add(name)
                break
        domain = name.lower().replace(" ", "") .replace(".", "") + ".com"
        cc = rng.choice(COUNTRIES)
        created = base + timedelta(days=rng.randint(0, 1800))
        t.customers.append({
            "n": n, "legal_name": name, "domain": domain, "email": f"billing@{domain}",
            "phone": f"+1{rng.randint(200, 989)}{rng.randint(200, 999)}{rng.randint(1000, 9999)}",
            "country": cc[0], "country_names": cc, "industry": rng.choice(INDUSTRIES),
            "created_at": created, "status": rng.choices(["active", "churned", "prospect"], [0.75, 0.15, 0.10])[0],
            "tier": rng.choice(["starter", "growth", "enterprise"]),
        })
    inv_no = 10000
    for c in t.customers:
        for _ in range(rng.randint(2, 4)):
            inv_no += 1
            issued = c["created_at"] + timedelta(days=rng.randint(10, 900))
            t.invoices.append({
                "invoice_id": f"INV-{inv_no}", "customer_n": c["n"],
                "amount_cents": rng.randint(5_000, 2_500_000), "currency": CURRENCY_BY_COUNTRY[c["country"]],
                "issued_at": issued, "due_at": issued + timedelta(days=rng.choice([15, 30, 45])),
                "status": rng.choices(["paid", "open", "void", "overdue"], [0.6, 0.25, 0.05, 0.10])[0],
            })
    tk = 5000
    for c in t.customers:
        for _ in range(rng.randint(1, 3)):
            tk += 1
            opened = c["created_at"] + timedelta(days=rng.randint(5, 900), hours=rng.randint(0, 23), minutes=rng.randint(0, 59))
            status = rng.choices(["open", "pending", "solved", "closed"], [0.2, 0.1, 0.4, 0.3])[0]
            closed = opened + timedelta(hours=rng.randint(1, 240)) if status in ("solved", "closed") else None
            who = rng.random()
            if who < 0.85:
                req = c["email"]
            else:
                req = f"{rng.choice(FIRST)}.{rng.choice(LAST)}@{c['domain']}"  # a colleague: domain-only match
            t.tickets.append({
                "ticket_id": f"T-{tk}", "customer_n": c["n"], "requester": req, "opened_at": opened,
                "closed_at": closed, "priority": rng.choice(["low", "medium", "high", "urgent"]),
                "category": rng.choice(CATEGORIES), "status": status,
            })
    rng.shuffle(t.tickets)
    return t


# ------------------------------------------------------------------- formatting
def fmt_date(dt: datetime, fmt: str) -> Any:
    if fmt == "epoch":
        return int(dt.timestamp())
    return dt.strftime(fmt)


def extra_value(kind: str, rng: random.Random, c: dict[str, Any] | None = None) -> Any:
    if kind == "person":
        return f"{rng.choice(FIRST).title()} {rng.choice(LAST).title()}"
    if kind == "note":
        return rng.choice(NOTES)
    if kind == "email":
        return f"ap@{c['domain']}" if c else f"{rng.choice(FIRST)}@example.com"
    if kind == "date":
        return (datetime(2024, 1, 1) + timedelta(days=rng.randint(0, 600))).strftime("%Y-%m-%d")
    if kind == "account_id":
        return f"ACC-{rng.randint(1, 60):05d}" if rng.random() < 0.3 else ""
    if kind == "tax_amount":
        return rng.randint(100, 40000)
    if kind == "tier":
        return c["tier"] if c else "starter"
    raise ValueError(kind)


def _set_nested(d: dict[str, Any], dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    for p in parts[:-1]:
        d = d.setdefault(p, {})
    d[parts[-1]] = value


# ------------------------------------------------------------------------ CRM
def render_crm(t: Truth, cfg: dict[str, Any], rng: random.Random, defects: list[Defect], inject: bool) -> tuple[list[str], list[dict]]:
    h, o = cfg["headers"], cfg["options"]
    status_map = STATUS_STYLES[o.get("status_style", "words")]
    rows: list[dict[str, Any]] = []
    for c in t.customers:
        cs = o.get("country_style", "codes")
        country = {"codes": c["country_names"][0], "names": c["country_names"][1]}.get(cs) or rng.choice(c["country_names"])
        values = {
            "source_customer_id": o["id_format"].format(n=c["n"]),
            "legal_name": c["legal_name"], "email": c["email"],
            "phone": rng.choice([c["phone"], f"({c['phone'][2:5]}) {c['phone'][5:8]}-{c['phone'][8:]}", c["phone"][2:]]),
            "country": country, "industry": c["industry"],
            "created_at": fmt_date(c["created_at"], o["date_format"]), "status": status_map[c["status"]],
            "contract_tier": c["tier"].title(),
        }
        row = {h[k]: v for k, v in values.items() if k in h}
        for col, kind in cfg.get("extras", {}).items():
            row[col] = extra_value(kind, rng, c)
        rows.append(row)

    if inject:
        picks = rng.sample(range(len(rows)), 14)
        def mark(i: int, dtype: str, fld: str | None, detail: str = "") -> None:
            defects.append(Defect("crm", i + 1, dtype, fld, detail))
        # missing email x3, invalid email x2
        for i in picks[0:3]:
            if "email" in h:
                rows[i][h["email"]] = ""
                mark(i, "missing_required", "email")
        for i in picks[3:5]:
            if "email" in h:
                rows[i][h["email"]] = rows[i][h["email"]].replace("@", " at ")
                mark(i, "invalid_email", "email")
        # dates in an alternate format (day > 12 so the primary format cannot parse them)
        if o["date_format"] != "epoch":
            for i in picks[5:8]:
                c = t.customers[i]
                d = c["created_at"].replace(day=rng.randint(13, 28))
                rows[i][h["created_at"]] = d.strftime(o["alt_date_format"])
                mark(i, "bad_date_format", "created_at", o["alt_date_format"])
        if "country" in h:
            for i in picks[8:10]:
                rows[i][h["country"]] = "Narnia"
                mark(i, "invalid_country", "country")
        i = picks[10]
        if o["date_format"] != "epoch":
            rows[i][h["created_at"]] = fmt_date(datetime(2031, 5, 4, tzinfo=UTC), o["date_format"])
            mark(i, "future_date", "created_at")
        # duplicates appended at the end: two exact copies and one conflicting copy
        exact = [dict(rows[picks[11]]), dict(rows[picks[12]])]
        conflict = dict(rows[picks[13]])
        conflict[h["legal_name"]] = conflict[h["legal_name"]] + " (old)"
        for r in exact:
            rows.append(r)
            defects.append(Defect("crm", len(rows), "duplicate_exact", None))
        rows.append(conflict)
        defects.append(Defect("crm", len(rows), "duplicate_conflict", "legal_name"))

    columns = list(rows[0].keys())
    return columns, rows


# -------------------------------------------------------------------- billing
def render_billing(t: Truth, cfg: dict[str, Any], rng: random.Random, defects: list[Defect], inject: bool) -> list[dict]:
    h, o = cfg["headers"], cfg["options"]
    out: list[dict[str, Any]] = []
    for inv in t.invoices:
        if o["amount_style"] == "major_string":
            amount: Any = f"{inv['amount_cents'] / 100:,.2f}"
        elif o["amount_style"] == "minor_int":
            amount = inv["amount_cents"]
        else:
            amount = round(inv["amount_cents"] / 100, 2)
        cur = rng.choice([inv["currency"], inv["currency"].lower()])
        values = {
            "invoice_id": inv["invoice_id"], "customer_ref": o["customer_ref_format"].format(n=inv["customer_n"]),
            "amount_cents": amount, "currency": cur,
            "issued_at": int(inv["issued_at"].timestamp()) if o["issued_style"] == "epoch" else inv["issued_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "due_at": inv["due_at"].strftime("%Y-%m-%d"),
            "status": rng.choice(INVOICE_STATUS[inv["status"]]),
        }
        rec: dict[str, Any] = {}
        for k, v in values.items():
            _set_nested(rec, h[k], v)
        for col, kind in cfg.get("extras", {}).items():
            _set_nested(rec, col, extra_value(kind, rng))
        out.append(rec)

    if inject:
        picks = rng.sample(range(len(out)), 12)
        def setf(i: int, key: str, value: Any) -> None:
            _set_nested(out[i], h[key], value)
        def mark(i: int, dtype: str, fld: str | None, detail: str = "") -> None:
            defects.append(Defect("billing", i + 1, dtype, fld, detail))
        for i in picks[0:3]:
            setf(i, "customer_ref", o["customer_ref_format"].format(n=9000 + i))
            mark(i, "orphan_reference", "customer_ref")
        for i in picks[3:5]:
            inv = t.invoices[i]
            neg = -inv["amount_cents"]
            setf(i, "amount_cents", f"-{inv['amount_cents'] / 100:,.2f}" if o["amount_style"] == "major_string" else neg)
            mark(i, "negative_amount", "amount_cents")
        for i in picks[5:7]:
            setf(i, "amount_cents", "N/A")
            mark(i, "unparseable_amount", "amount_cents")
        for i in picks[7:9]:
            alias = {"USD": "dollars", "EUR": "euro", "GBP": "pounds"}.get(t.invoices[i]["currency"], "dollars")
            setf(i, "currency", alias)
            mark(i, "invalid_currency", "currency")
        for i in picks[9:11]:
            inv = t.invoices[i]
            issued = inv["due_at"]
            due = inv["issued_at"]
            setf(i, "issued_at", int(issued.timestamp()) if o["issued_style"] == "epoch" else issued.strftime("%Y-%m-%dT%H:%M:%SZ"))
            setf(i, "due_at", due.strftime("%Y-%m-%d"))
            mark(i, "dates_swapped", "due_at")
        i = picks[11]
        setf(i, "invoice_id", "")
        mark(i, "missing_required", "invoice_id")
    return out


# -------------------------------------------------------------------- support
def render_support(t: Truth, cfg: dict[str, Any], rng: random.Random, defects: list[Defect], inject: bool) -> tuple[list[str], list[dict]]:
    h, o = cfg["headers"], cfg["options"]
    pstyle = PRIORITY_STYLES[o.get("priority_style", "words")]
    known_emails = {c["email"] for c in t.customers}
    rows: list[dict[str, Any]] = []
    for tk in t.tickets:
        values = {
            "ticket_id": tk["ticket_id"], "customer_ref": tk["requester"],
            "opened_at": tk["opened_at"].replace(tzinfo=None), "closed_at": tk["closed_at"].replace(tzinfo=None) if tk["closed_at"] else None,
            "priority": rng.choice(pstyle[tk["priority"]]), "category": tk["category"],
            "status": rng.choice(TICKET_STATUS[tk["status"]]),
        }
        row = {h[k]: v for k, v in values.items() if k in h}
        for col, kind in cfg.get("extras", {}).items():
            row[col] = extra_value(kind, rng)
        rows.append(row)
    # domain-only identity matches are a property of the data, not an injected defect,
    # but they need a human decision, so they're labelled too.
    if inject:
        for i, tk in enumerate(t.tickets):
            if tk["requester"] not in known_emails:
                defects.append(Defect("support", i + 1, "identity_domain_only", "customer_ref"))
        closed_idx = [i for i, tk in enumerate(t.tickets) if tk["closed_at"] and tk["requester"] in known_emails]
        open_idx = [i for i, tk in enumerate(t.tickets) if tk["requester"] in known_emails]
        swapped = rng.sample(closed_idx, 2)
        for i in swapped:
            r = rows[i]
            r[h["opened_at"]], r[h["closed_at"]] = r[h["closed_at"]], r[h["opened_at"]]
            defects.append(Defect("support", i + 1, "dates_swapped", "closed_at"))
        rest = [i for i in open_idx if i not in swapped]
        picks = rng.sample(rest, 5)
        for i in picks[0:2]:
            rows[i][h["priority"]] = "ASAP"
            defects.append(Defect("support", i + 1, "invalid_enum", "priority"))
        for i in picks[2:4]:
            rows[i][h["customer_ref"]] = f"someone@unknown-{i}.io"
            defects.append(Defect("support", i + 1, "orphan_reference", "customer_ref"))
        rows[picks[4]][h["opened_at"]] = None
        defects.append(Defect("support", picks[4] + 1, "missing_required", "opened_at"))
    return list(rows[0].keys()), rows


# ---------------------------------------------------------------------- usage
def render_usage(t: Truth, cfg: dict[str, Any], rng: random.Random, defects: list[Defect], inject: bool) -> list[dict]:
    """Product usage events (change request CR-1), one JSON object per line."""
    h, o = cfg["headers"], cfg["options"]
    paying = [c for c in t.customers if c["tier"] != "starter" and c["status"] == "active"]
    events: list[dict[str, Any]] = []
    n = 0
    for c in paying:
        for _ in range(rng.randint(1, 4)):
            n += 1
            when = datetime(2024, 6, 1, tzinfo=UTC) + timedelta(minutes=rng.randint(0, 200_000))
            etype = rng.choice(["api_call", "api_call", "export", "seat_added", "login"])
            values = {"event_id": f"evt_{n:06d}", "customer_ref": o["customer_ref_format"].format(n=c["n"]),
                      "event_type": etype, "occurred_at": int(when.timestamp() * 1000),
                      "quantity": rng.randint(1, 500) if etype == "api_call" else 1}
            rec: dict[str, Any] = {}
            for k, v in values.items():
                _set_nested(rec, h[k], v)
            events.append(rec)
    rng.shuffle(events)
    if inject:
        starters = [c for c in t.customers if c["tier"] == "starter"]
        for c in rng.sample(starters, 3):
            n += 1
            rec = {}
            for k, v in {"event_id": f"evt_{n:06d}", "customer_ref": o["customer_ref_format"].format(n=c["n"]),
                         "event_type": "api_call", "occurred_at": 1725000000000, "quantity": 10}.items():
                _set_nested(rec, h[k], v)
            events.append(rec)
            defects.append(Defect("usage", len(events), "plan_violation", "customer_ref"))
        for i in rng.sample(range(len(events) - 3), 2):
            _set_nested(events[i], h["quantity"], -5)
            defects.append(Defect("usage", i + 1, "negative_quantity", "quantity"))
    return events


# ---------------------------------------------------------------------- writers
def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def write_xlsx(path: Path, columns: list[str], rows: list[dict], banner: bool) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Tickets"
    if banner:
        ws.append([f"HelpDesk export - generated {datetime(2024, 11, 2):%Y-%m-%d} - confidential"])
        ws.append([])
    ws.append(columns)
    for r in rows:
        ws.append([r.get(c) for c in columns])
    # fixed document timestamps, so regenerating produces byte-identical files
    import io
    import zipfile

    fixed = datetime(2024, 11, 2, 9, 0, 0)
    wb.properties.created = wb.properties.modified = fixed
    buf = io.BytesIO()
    wb.save(buf)
    src = zipfile.ZipFile(io.BytesIO(buf.getvalue()))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "docProps/core.xml":
                import re
                data = re.sub(rb"(<dcterms:modified[^>]*>)[^<]*", rb"\g<1>2024-11-02T09:00:00Z", data)
            zi = zipfile.ZipInfo(info.filename, date_time=(2024, 11, 2, 9, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            out.writestr(zi, data)


def generate(scenario_name: str, out_dir: Path, gt_dir: Path, inject: bool = True) -> dict[str, Any]:
    sc = load_scenario(scenario_name)
    rng = random.Random(sc.get("seed", 0))
    truth = build_truth(rng)
    out_dir.mkdir(parents=True, exist_ok=True)
    gt_dir.mkdir(parents=True, exist_ok=True)
    defects: list[Defect] = []
    files: dict[str, str] = {}
    mappings: dict[str, dict[str, str | None]] = {}

    for source, cfg in sc["sources"].items():
        mapping = {header: canon for canon, header in cfg["headers"].items()}
        for extra in cfg.get("extras", {}):
            mapping[extra] = None
        mappings[source] = mapping
        path = out_dir / FILE_NAMES[source]
        if source == "crm":
            cols, rows = render_crm(truth, cfg, random.Random(rng.random()), defects, inject)
            write_csv(path, cols, rows)
        elif source == "billing":
            records = render_billing(truth, cfg, random.Random(rng.random()), defects, inject)
            path.write_text(json.dumps(records, indent=1), encoding="utf-8")
        elif source == "support":
            cols, rows = render_support(truth, cfg, random.Random(rng.random()), defects, inject)
            write_xlsx(path, cols, rows, cfg["options"].get("banner", False))
        elif source == "usage":
            events = render_usage(truth, cfg, random.Random(rng.random()), defects, inject)
            path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
        files[source] = str(path)

    gt = {
        "scenario": scenario_name,
        "description": sc.get("description", "").strip(),
        "files": {k: Path(v).name for k, v in files.items()},
        "mappings": mappings,
        "expected_transforms": sc.get("expected_transforms", {}),
        "expected_drift": sc.get("expected_drift"),
        "drift_of": sc.get("drift_of"),
        "defects": [d.__dict__ for d in defects],
        "counts": {"customers": len(truth.customers), "invoices": len(truth.invoices), "tickets": len(truth.tickets)},
    }
    (gt_dir / f"{scenario_name}.json").write_text(json.dumps(gt, indent=2), encoding="utf-8")
    return gt


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", default="baseline", help="scenario name or 'all'")
    ap.add_argument("--out", type=Path, default=None, help="output dir (default data/samples, or <out>/<scenario> for 'all')")
    ap.add_argument("--ground-truth", type=Path, default=REPO / "data" / "ground_truth")
    args = ap.parse_args()
    names = all_scenarios() if args.scenario == "all" else [args.scenario]
    for name in names:
        if args.out is None:
            out = REPO / "data" / "samples" if name == "baseline" else REPO / "data" / "samples" / name
        else:
            out = args.out / name
        gt = generate(name, out, args.ground_truth)
        print(f"{name}: {len(gt['defects'])} labelled defects -> {out}")


if __name__ == "__main__":
    main()
