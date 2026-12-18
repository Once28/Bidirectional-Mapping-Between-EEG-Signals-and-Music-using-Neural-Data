#!/usr/bin/env python3
"""Reconcile trade promotion spend: plan against customer invoices and deductions, per customer and period. Read-only.

  trade_spend_reconcile.py --plan plan.csv --deductions deductions.csv
  trade_spend_reconcile.py --plan plan.csv --invoices promo-invoices.csv --deductions deductions.csv
  trade_spend_reconcile.py --plan plan.csv --deductions ded.csv --tolerance-percent 5 --out report.csv
  trade_spend_reconcile.py --plan plan.csv --deductions ded.csv --map customer="Sold-to" --map amount="Claim $"

Each file is a CSV with one row per line. Columns are found by common names (see Canonical names below).
  plan        planned promotion spend: customer, period, amount, and optionally promo_id
  invoices    promotion invoices or claims billed to you (bill-backs, scan claims): customer, period or date,
              amount, optionally promo_id and document id
  deductions  customer short-payments taken against promotions: same columns as invoices
A row with a date and no period gets the period YYYY-MM from the date. Periods must be written the same way
in every file (2026-11 is not 2026-M11).

What it checks:
  adds up     per customer and period: planned, invoiced, deducted, spent (= invoiced + deducted), left
  unplanned   a deduction or invoice whose customer and period (and promo_id, when both sides have one) has no
              plan line: FAIL "unplanned deduction" / "invoice without a plan"
  over-spend  spent above plan by more than --tolerance-percent of plan (default from
              references/thresholds.json), per customer and period and per promotion when ids are given: FAIL
  duplicates  the same document id twice in one file: FAIL
  readable    a row with an unreadable amount, a missing customer or period, or a customer and period with
              more than one currency: NOT VERIFIED (that row or group is not counted as fine)
Unspent plan is listed for information. Negative amounts (credits, reversals) are counted as given and listed.

--out writes the per customer and period table to a NEW CSV; it refuses to overwrite a file.

Canonical names for --map canonical=header: customer period date promo_id amount currency document.

This is arithmetic on the user's own files. It does not judge whether a deduction is valid under a customer
agreement or how spend should be accounted for; that is for finance and the account team to decide.

Exit codes: 0 = pass, 1 = fail (unplanned deduction, invoice without a plan, over-spend, duplicate document),
            2 = not verified (unreadable rows, mixed currencies) or blocked (missing file, no plan rows,
                columns it cannot map). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
THRESHOLDS = HERE.parent / "references" / "thresholds.json"

ALIASES = {
    "customer": ["customer", "customer_id", "customer_name", "account", "account_id", "retailer", "sold_to",
                 "banner", "payer"],
    "period": ["period", "fiscal_period", "month", "promo_period", "period_id"],
    "date": ["date", "deduction_date", "invoice_date", "claim_date", "posting_date", "doc_date"],
    "promo_id": ["promo_id", "promotion_id", "promo", "promotion", "event_id", "deal_id", "tpm_id"],
    "amount": ["amount", "planned_spend", "plan_amount", "spend", "planned_amount", "deduction_amount",
               "invoice_amount", "claim_amount", "value", "net_amount"],
    "currency": ["currency", "ccy", "curr"],
    "document": ["document", "document_id", "deduction_id", "deduction_number", "invoice_number", "invoice_no",
                 "claim_id", "claim_number", "reference", "doc_id"],
}
REQUIRED = ["customer", "amount"]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def money(text):
    """Parse an amount; None if empty, ValueError if unreadable."""
    s = (text or "").strip()
    if s == "":
        return None
    s = re.sub(r"^[^\d\-\(\.]+", "", s).replace(",", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    if not value.is_finite():
        raise ValueError(text)
    return -value if neg else value


def load_thresholds():
    try:
        data = json.loads(THRESHOLDS.read_text(encoding="utf-8"))
        return data.get("thresholds", {})
    except (OSError, ValueError):
        return {}


def map_headers(headers, mapping):
    found = {}
    normed = {norm(h): h for h in headers}
    for canon, actual in mapping.items():
        if actual in headers:
            found[canon] = actual
        elif norm(actual) in normed:
            found[canon] = normed[norm(actual)]
    for canon, names in ALIASES.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    return found


def read_file(kind, path, mapping, out):
    """Return (rows, blocked_reason). Each row: dict with customer, period, promo, amount, currency, doc, where."""
    if not path.exists():
        return None, f"{kind} file {path} does not exist"
    if path.is_dir():
        return None, f"{kind} path {path} is a folder; give a CSV file"
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            raw = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return None, f"cannot read {kind} file {path.name}: {exc}"
    cols = map_headers(headers, mapping)
    missing = [c for c in REQUIRED if c not in cols]
    if "period" not in cols and "date" not in cols:
        missing.append("period (or date)")
    if missing:
        return None, (f"{kind} file {path.name}: no column for {', '.join(missing)}; columns seen: "
                      f"{', '.join(headers) or '(none)'}. Name them with --map, e.g. --map {missing[0].split()[0]}=\"<header>\"")
    out.append(f"{kind}: {path.name}, {len(raw)} rows, columns " +
               ", ".join(f"{c}={cols[c]}" for c in ALIASES if c in cols))
    rows = []
    for i, r in enumerate(raw, 2):
        get = lambda c: (r.get(cols[c]) or "").strip() if c in cols else ""
        where = f"{path.name} row {i}"
        period = get("period")
        if not period and get("date"):
            m = re.match(r"^(\d{4})-(\d{2})-\d{2}", get("date"))
            period = f"{m.group(1)}-{m.group(2)}" if m else ""
        row = dict(customer=get("customer"), period=period, promo=get("promo_id"), currency=get("currency").upper(),
                   doc=get("document"), where=where, problem=None, amount=None)
        if not any((v or "").strip() for v in r.values()):
            continue
        try:
            row["amount"] = money(get("amount"))
        except ValueError:
            row["problem"] = f"unreadable amount {get('amount')!r}"
        if row["problem"] is None and row["amount"] is None:
            row["problem"] = "no amount"
        if not row["customer"]:
            row["problem"] = "no customer"
        elif not row["period"]:
            row["problem"] = "no period and no readable YYYY-MM-DD date"
        rows.append(row)
    return rows, None


def fmt(d):
    return f"{d:,.2f}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", type=pathlib.Path, required=True, help="CSV of planned promotion spend")
    ap.add_argument("--invoices", type=pathlib.Path, help="CSV of promotion invoices or claims billed to you")
    ap.add_argument("--deductions", type=pathlib.Path, help="CSV of customer deductions taken against promotions")
    ap.add_argument("--tolerance-percent", help="over-spend allowed above plan, in percent of plan "
                    "(default from references/thresholds.json)")
    ap.add_argument("--map", action="append", default=[], metavar="CANONICAL=HEADER",
                    help="name a column the script missed; same mapping for every file")
    ap.add_argument("--out", type=pathlib.Path, help="write the per customer and period table to this NEW CSV")
    args = ap.parse_args()

    out, fails, notver, info = [], [], [], []

    def finish(code, last):
        for line in out:
            print(line)
        print(last)
        return code

    if not args.invoices and not args.deductions:
        return finish(2, "blocked: give --deductions, --invoices or both, to compare with the plan")
    mapping = {}
    for m in args.map:
        if "=" not in m:
            return finish(2, f"blocked: --map {m!r} is not canonical=header")
        k, v = m.split("=", 1)
        if k.strip() not in ALIASES:
            return finish(2, f"blocked: --map {k.strip()!r} is not a canonical name; use one of {', '.join(ALIASES)}")
        mapping[k.strip()] = v.strip()
    if args.out and args.out.exists():
        return finish(2, f"blocked: {args.out} exists; --out only writes a new file")

    th = load_thresholds()
    tol_entry = th.get("overspend_tolerance_percent", {})
    tol_text = args.tolerance_percent if args.tolerance_percent is not None else str(tol_entry.get("value", "0"))
    try:
        tol = Decimal(tol_text.rstrip("%"))
        if tol < 0:
            raise InvalidOperation
    except InvalidOperation:
        return finish(2, f"blocked: --tolerance-percent {tol_text!r} is not a number of 0 or more")
    src = "given with --tolerance-percent" if args.tolerance_percent is not None else (
        "from references/thresholds.json" + ("" if tol_entry.get("verified") else ", a default to replace with your policy"))
    out.append(f"over-spend tolerance: {tol}% of plan ({src})")

    files = {}
    for kind, path in (("plan", args.plan), ("invoices", args.invoices), ("deductions", args.deductions)):
        if path is None:
            continue
        rows, why = read_file(kind, path, mapping, out)
        if why:
            return finish(2, f"blocked: {why}")
        files[kind] = rows
    if not [r for r in files["plan"] if r["problem"] is None]:
        return finish(2, "blocked: no readable plan rows, so there is nothing to reconcile against")

    # duplicates and unreadable rows
    for kind, rows in files.items():
        seen = {}
        for r in rows:
            if r["problem"]:
                notver.append(f"NOT VERIFIED {r['where']} ({kind}): {r['problem']}; not counted")
                continue
            if r["amount"] < 0:
                info.append(f"INFO {r['where']} ({kind}): negative amount {fmt(r['amount'])} counted as a credit")
            if r["doc"]:
                key = (r["customer"], r["doc"])
                if key in seen:
                    fails.append(f"FAIL {kind}: document {r['doc']} for {r['customer']} appears twice "
                                 f"({seen[key]} and {r['where']})")
                else:
                    seen[key] = r["where"]

    good = {k: [r for r in v if r["problem"] is None] for k, v in files.items()}
    groups = {}

    def group(c, p):
        return groups.setdefault((c, p), {"plan": Decimal(0), "invoices": Decimal(0), "deductions": Decimal(0),
                                          "currencies": set(), "promos": {}})

    for r in good["plan"]:
        g = group(r["customer"], r["period"])
        g["plan"] += r["amount"]
        if r["currency"]:
            g["currencies"].add(r["currency"])
        if r["promo"]:
            pr = g["promos"].setdefault(r["promo"], {"plan": Decimal(0), "spent": Decimal(0)})
            pr["plan"] += r["amount"]
    planned_keys = set(groups)

    for kind in ("invoices", "deductions"):
        label = "unplanned deduction" if kind == "deductions" else "invoice without a plan"
        for r in good.get(kind, []):
            key = (r["customer"], r["period"])
            ref = f" {r['doc']}" if r["doc"] else ""
            amt = f"{fmt(r['amount'])}{' ' + r['currency'] if r['currency'] else ''}"
            if key not in planned_keys:
                fails.append(f"FAIL {label}{ref}: {r['customer']} {r['period']} {amt} ({r['where']}); "
                             f"no plan line for this customer and period")
                g = group(*key)
                g[kind] += r["amount"]
                if r["currency"]:
                    g["currencies"].add(r["currency"])
                continue
            g = groups[key]
            if r["promo"] and g["promos"] and r["promo"] not in g["promos"]:
                fails.append(f"FAIL {label}{ref}: {r['customer']} {r['period']} promo {r['promo']} {amt} "
                             f"({r['where']}); the plan for this customer and period has no such promotion")
            elif r["promo"] and r["promo"] in g["promos"]:
                g["promos"][r["promo"]]["spent"] += r["amount"]
            g[kind] += r["amount"]
            if r["currency"]:
                g["currencies"].add(r["currency"])

    table = []
    over_count = 0
    for (c, p) in sorted(groups):
        g = groups[(c, p)]
        spent = g["invoices"] + g["deductions"]
        left = g["plan"] - spent
        table.append([c, p, g["plan"], g["invoices"], g["deductions"], spent, left])
        if len(g["currencies"]) > 1:
            notver.append(f"NOT VERIFIED {c} {p}: more than one currency ({', '.join(sorted(g['currencies']))}); "
                          f"amounts cannot be added without rates")
            continue
        if (c, p) not in planned_keys:
            continue
        limit = g["plan"] * (1 + tol / 100)
        if spent > limit:
            over_count += 1
            fails.append(f"FAIL over-spend: {c} {p} spent {fmt(spent)} against plan {fmt(g['plan'])}, "
                         f"over by {fmt(spent - g['plan'])}")
        else:
            for pid, pr in sorted(g["promos"].items()):
                if pr["spent"] > pr["plan"] * (1 + tol / 100):
                    over_count += 1
                    fails.append(f"FAIL over-spend: {c} {p} promo {pid} spent {fmt(pr['spent'])} against plan "
                                 f"{fmt(pr['plan'])}, over by {fmt(pr['spent'] - pr['plan'])}")
            if left > 0:
                info.append(f"INFO {c} {p}: {fmt(left)} of plan {fmt(g['plan'])} not spent yet")

    out.append("")
    out.append("customer | period | planned | invoiced | deducted | spent | left")
    for row in table:
        out.append(" | ".join(row[:2] + [fmt(v) for v in row[2:]]))
    tot = [sum((r[i] for r in table), Decimal(0)) for i in range(2, 7)]
    out.append("TOTAL | | " + " | ".join(fmt(v) for v in tot))
    out.append("")
    out.append(f"checked {len(groups)} customer and period groups; {len(planned_keys)} have a plan")
    out.extend(fails)
    out.extend(notver)
    out.extend(info)

    if args.out:
        try:
            with open(args.out, "x", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["customer", "period", "planned", "invoiced", "deducted", "spent", "left"])
                for row in table:
                    w.writerow(row[:2] + [str(v) for v in row[2:]])
            out.append(f"table written to {args.out}")
        except FileExistsError:
            return finish(2, f"blocked: {args.out} exists; --out only writes a new file")

    if fails:
        kinds = []
        n_unpl = sum("unplanned deduction" in f for f in fails)
        n_inv = sum("invoice without a plan" in f for f in fails)
        n_dup = sum("appears twice" in f for f in fails)
        if n_unpl:
            kinds.append(f"{n_unpl} unplanned deduction(s)")
        if n_inv:
            kinds.append(f"{n_inv} invoice(s) without a plan")
        if over_count:
            kinds.append(f"{over_count} over-spend(s)")
        if n_dup:
            kinds.append(f"{n_dup} duplicate document(s)")
        extra = f"; {len(notver)} not verified" if notver else ""
        return finish(1, f"RESULT fail: {', '.join(kinds)}{extra}")
    if notver:
        return finish(2, f"RESULT not verified: {len(notver)} row(s) or group(s) could not be checked")
    return finish(0, f"RESULT pass: {len(planned_keys)} planned customer and period groups reconcile; "
                     f"no unplanned spend, no over-spend")


if __name__ == "__main__":
    sys.exit(main())
