#!/usr/bin/env python3
"""Check grant spend against the grant budget and the grant's terms. Read-only; Decimal arithmetic.

  grant_budget_check.py budget.csv actuals.csv --terms terms.csv
  grant_budget_check.py budget.csv actuals.csv --terms terms.csv --variance 10 --base-exclude Equipment
  grant_budget_check.py budget.csv actuals.csv --map line="Budget category" --map amount="Approved USD"

Files (CSV, one header row; columns are found by common names, --map canonical=header names one it missed):
  budget.csv   one row per grant, budget line and (optional) period:
               grant, line, amount, [period], [variance_pct], [type]
  actuals.csv  one row per expense charged to a grant:
               date, grant, line, amount, [description], [type]
  terms.csv    one row per grant: grant, start, end, [indirect_cap_pct], [variance_pct], [restricted], [base_exclude]

Periods in the budget are YYYY, YYYY-MM or YYYY-Qn. A line with periods is compared period by period; a line
without one is compared over the whole grant. Spend in a period the line has no budget for counts against zero.

What it checks, per grant:
  over-spend   actual spend per line (and period) above budget x (1 + allowed variance). The variance comes
               from the budget row, then the terms row, then --variance, then references/grant-rules.json (0).
  period       every expense dated inside the grant's start and end dates (from --terms)
  restricted   spend charged to a line that is not in that grant's budget. A restricted grant (the default
               when the terms say nothing) fails; a grant marked unrestricted gets a warning.
  indirect     indirect spend / direct base above the cap in the terms, for actuals and for the budget.
               The base is direct spend on budgeted lines minus --base-exclude lines and the terms'
               base_exclude lines (separated by ;). Indirect lines are typed "indirect" or named with a word
               in references/grant-rules.json.
Under-spend is listed for information. Spend outside the period still counts in the line totals.

It checks arithmetic against the budget and terms you give. It does not read the award agreement, decide
whether a cost is allowable under a funder's rules or under 2 CFR 200, or replace an audit. Not accounting or
legal advice; a qualified person signs off.

Exit codes: 0 = pass, 1 = fail (over-spend, spend outside the period, restricted funds used off-budget,
            indirect rate above the cap), 2 = not verified (no terms for a grant, no cap, unreadable amount
            or date) or blocked (a file missing, a column it cannot map, no rows). The last line is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "grant-rules.json"

ALIASES = {
    "grant": ["grant", "grant_id", "grant_code", "award", "award_id", "award_number", "fund", "fund_code"],
    "line": ["line", "budget_line", "line_item", "category", "budget_category", "cost_category", "account"],
    "amount": ["amount", "budget", "budgeted", "approved", "actual", "spend", "spent", "cost", "debit"],
    "period": ["period", "budget_period", "quarter", "month", "year"],
    "variance_pct": ["variance_pct", "variance", "allowed_variance", "variance_percent", "tolerance_pct"],
    "type": ["type", "cost_type", "kind", "direct_indirect"],
    "date": ["date", "txn_date", "transaction_date", "posted", "posting_date", "expense_date", "paid_on"],
    "description": ["description", "memo", "payee", "vendor", "details"],
    "start": ["start", "start_date", "period_start", "grant_start", "begins"],
    "end": ["end", "end_date", "period_end", "grant_end", "ends"],
    "indirect_cap_pct": ["indirect_cap_pct", "indirect_cap", "idc_cap", "fa_cap", "indirect_rate_cap", "overhead_cap"],
    "restricted": ["restricted", "restriction", "is_restricted"],
    "base_exclude": ["base_exclude", "excluded_from_base", "mtdc_exclude"],
}
NEEDED = {"budget": ["grant", "line", "amount"], "actuals": ["date", "grant", "line", "amount"],
          "terms": ["grant", "start", "end"]}
CENT = Decimal("0.01")


def norm(name):
    return re.sub(r"[^a-z0-9&]+", "_", str(name).strip().lower()).strip("_")


def key(text):
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def money(text):
    """Parse an amount; None if empty, ValueError if unreadable."""
    s = str(text or "").strip()
    if s == "":
        return None
    s = re.sub(r"^[^\d\-\(\.]+", "", s).replace(",", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    try:
        value = Decimal(s.strip("()"))
    except InvalidOperation:
        raise ValueError(text)
    return -value if neg else value


def pct(text):
    s = str(text or "").strip().rstrip("%").strip()
    if s == "":
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(text)


def q(d):
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_date(text):
    s = str(text or "").strip()
    if not s:
        return None
    return datetime.date.fromisoformat(s[:10])


def parse_period(label):
    """(start, end) for YYYY, YYYY-MM or YYYY-Qn; ValueError otherwise."""
    s = label.strip().upper()
    m = re.fullmatch(r"(\d{4})", s)
    if m:
        y = int(m.group(1))
        return datetime.date(y, 1, 1), datetime.date(y, 12, 31)
    m = re.fullmatch(r"(\d{4})-?Q([1-4])", s)
    if m:
        y, n = int(m.group(1)), int(m.group(2))
        start = datetime.date(y, 3 * n - 2, 1)
        end = datetime.date(y + 1, 1, 1) if n == 4 else datetime.date(y, 3 * n + 1, 1)
        return start, end - datetime.timedelta(days=1)
    m = re.fullmatch(r"(\d{4})-(\d{2})", s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        start = datetime.date(y, mo, 1)
        end = datetime.date(y + 1, 1, 1) if mo == 12 else datetime.date(y, mo + 1, 1)
        return start, end - datetime.timedelta(days=1)
    raise ValueError(label)


def label_like(sample, d):
    s = sample.strip().upper()
    if re.fullmatch(r"\d{4}", s):
        return f"{d.year}"
    if "Q" in s:
        return f"{d.year}-Q{(d.month - 1) // 3 + 1}"
    return f"{d.year}-{d.month:02d}"


def read_table(path, mapping, kind):
    """Rows as dicts of canonical -> text, the headers, and the missing needed columns."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    normed = {norm(h): h for h in headers}
    cols = {}
    for canon, actual in mapping.items():
        if actual in headers:
            cols[canon] = actual
        elif norm(actual) in normed:
            cols[canon] = normed[norm(actual)]
    for canon, names in ALIASES.items():
        if canon in cols:
            continue
        for n in names:
            if n in normed and normed[n] not in cols.values():
                cols[canon] = normed[n]
                break
    out = []
    for i, row in enumerate(rows, 2):
        rec = {c: (row.get(h) or "").strip() for c, h in cols.items()}
        rec["_row"] = i
        if any(v for k, v in rec.items() if k != "_row"):
            out.append(rec)
    return out, headers, [c for c in NEEDED[kind] if c not in cols]


def yes(text, default=True):
    s = key(text)
    if s in ("", "?"):
        return default
    return s not in ("no", "n", "false", "0", "unrestricted", "none")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("budget", help="CSV of budget lines: grant, line, amount, optional period and variance_pct")
    p.add_argument("actuals", help="CSV of spend: date, grant, line, amount")
    p.add_argument("--terms", help="CSV of grant terms: grant, start, end, indirect_cap_pct, variance_pct, restricted")
    p.add_argument("--variance", help="allowed over-spend per line in percent when the budget and terms give none")
    p.add_argument("--base-exclude", action="append", default=[], metavar="LINE",
                   help="direct line left out of the indirect cost base, for example Equipment (repeatable)")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    args = p.parse_args()

    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = (x.strip() for x in m.split("=", 1))
        if k not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(ALIASES)}")
            return 2
        mapping[k] = v

    try:
        rules = json.loads(RULES_FILE.read_text(encoding="utf-8"))
        default_var = Decimal(str(rules["default_variance_pct"]["value"]))
        indirect_words = [key(w) for w in rules["indirect_line_words"]["value"]]
    except (OSError, ValueError, KeyError, InvalidOperation):
        default_var, indirect_words = Decimal(0), ["indirect", "overhead", "f&a"]
    try:
        cli_var = pct(args.variance) if args.variance is not None else None
    except ValueError:
        print(f"blocked: --variance {args.variance!r} is not a number")
        return 2

    tables = {}
    for kind, path in (("budget", args.budget), ("actuals", args.actuals), ("terms", args.terms)):
        if path is None:
            continue
        path = pathlib.Path(path)
        if not path.is_file():
            print(f"blocked: the {kind} file {path} does not exist")
            return 2
        try:
            rows, headers, missing = read_table(path, mapping, kind)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read the {kind} file {path}: {exc}")
            return 2
        if missing:
            print(f"columns seen in {path.name}: {', '.join(headers) or '(none)'}")
            print(f"blocked: the {kind} file has no {', '.join(missing)} column; name it with --map {missing[0]}=<header>")
            return 2
        if not rows:
            print(f"blocked: the {kind} file {path} has no rows")
            return 2
        tables[kind] = rows

    fails, unverified, warns, info, fine = [], [], [], [], []
    terms = {}
    for t in tables.get("terms", []):
        g = key(t["grant"])
        try:
            terms[g] = {"start": parse_date(t.get("start")), "end": parse_date(t.get("end")),
                        "cap": pct(t.get("indirect_cap_pct")), "var": pct(t.get("variance_pct")),
                        "restricted": yes(t.get("restricted")), "name": t["grant"],
                        "exclude": {key(x) for x in (t.get("base_exclude") or "").split(";") if x.strip()}}
        except ValueError as exc:
            unverified.append(f"terms row {t['_row']} ({t['grant']}): unreadable value {exc}")
            terms[g] = None

    def is_indirect(rec):
        if key(rec.get("type")) in ("indirect", "overhead", "idc"):
            return True
        if key(rec.get("type")) == "direct":
            return False
        name = key(rec.get("line"))
        return any(w == name or re.search(r"(^|[^a-z])" + re.escape(w) + r"($|[^a-z])", name) for w in indirect_words)

    # budget: grant -> line -> list of (label, start, end, amount, var)
    budget, names, indirect_lines = {}, {}, set()
    for b in tables["budget"]:
        g, ln = key(b["grant"]), key(b["line"])
        if not g or not ln:
            unverified.append(f"budget row {b['_row']}: no grant or no line")
            continue
        names.setdefault(g, b["grant"])
        names.setdefault((g, ln), b["line"])
        if is_indirect(b):
            indirect_lines.add((g, ln))
        try:
            amt, var = money(b["amount"]), pct(b.get("variance_pct"))
            label = (b.get("period") or "").strip()
            start, end = parse_period(label) if label else (None, None)
        except ValueError as exc:
            unverified.append(f"budget row {b['_row']} ({b['grant']} / {b['line']}): unreadable value {exc}")
            budget.setdefault(g, {}).setdefault(ln, []).append(None)
            continue
        if amt is None:
            unverified.append(f"budget row {b['_row']} ({b['grant']} / {b['line']}): no amount")
            budget.setdefault(g, {}).setdefault(ln, []).append(None)
            continue
        slots = budget.setdefault(g, {}).setdefault(ln, [])
        same = [s for s in slots if s and s["label"] == label]
        if same:
            warns.append(f"{b['grant']} / {b['line']} {label or '(whole grant)'}: more than one budget row; amounts added")
            same[0]["amount"] += amt
        else:
            slots.append({"label": label, "start": start, "end": end, "amount": amt, "var": var, "spent": Decimal(0)})

    # actuals
    spent_by = {}  # (g, ln) -> Decimal, for lines not in the budget
    direct_base, indirect_spent, grants_seen, rows_checked = {}, {}, set(), 0
    for a in tables["actuals"]:
        g, ln = key(a["grant"]), key(a["line"])
        where = f"actuals row {a['_row']}"
        if not g:
            info.append(f"{where}: not charged to a grant, not checked")
            continue
        names.setdefault(g, a["grant"])
        names.setdefault((g, ln), a["line"])
        try:
            amt, d = money(a["amount"]), parse_date(a.get("date"))
        except ValueError as exc:
            unverified.append(f"{a['grant']} {where}: unreadable value {exc}")
            continue
        if amt is None or d is None:
            unverified.append(f"{a['grant']} {where}: no {'amount' if amt is None else 'date'}")
            continue
        rows_checked += 1
        grants_seen.add(g)
        t = terms.get(g)
        if "terms" in tables and g not in terms:
            pass  # reported once per grant below
        elif t and t["start"] and t["end"]:
            if d < t["start"] or d > t["end"]:
                fails.append(f"{a['grant']}: {where} dated {d} is outside the grant period {t['start']} to {t['end']} "
                             f"({a['line']}, {q(amt)}{', ' + a['description'] if a.get('description') else ''})")
        elif t:
            unverified.append(f"{a['grant']}: {where}: the terms have no start or end date, so the period is not checked")
        indirect = (g, ln) in indirect_lines or is_indirect(a)
        slots = budget.get(g, {}).get(ln)
        if slots is None:
            spent_by[(g, ln)] = spent_by.get((g, ln), Decimal(0)) + amt
            if indirect:
                indirect_spent[g] = indirect_spent.get(g, Decimal(0)) + amt
            continue
        if indirect:
            indirect_spent[g] = indirect_spent.get(g, Decimal(0)) + amt
        else:
            direct_base.setdefault(g, {}).setdefault(ln, Decimal(0))
            direct_base[g][ln] += amt
        live = [s for s in slots if s]
        if not live:
            continue
        match = [s for s in live if s["start"] is None or s["start"] <= d <= s["end"]]
        if match:
            match[0]["spent"] += amt
        else:
            label = label_like(live[0]["label"], d) if live[0]["label"] else "?"
            extra = {"label": label, "start": None, "end": None, "amount": Decimal(0), "var": None,
                     "spent": amt, "_nobudget": True}
            hit = [s for s in slots if s and s.get("_nobudget") and s["label"] == label]
            if hit:
                hit[0]["spent"] += amt
            else:
                slots.append(extra)

    if not rows_checked and not unverified:
        print("blocked: no spend rows with a grant, a date and an amount")
        return 2

    print(f"grant budget check: {rows_checked} spend rows on {len(grants_seen)} grant(s); "
          f"{sum(len(v) for v in budget.values())} budget lines")
    print(f"terms: {args.terms or 'none given (period and indirect cap not checked)'}; "
          f"default allowed variance {cli_var if cli_var is not None else default_var}%")
    if "terms" not in tables:
        unverified.append("no --terms file: spend dates against the grant period and the indirect cap are not checked")
    for g in sorted(grants_seen | set(budget)):
        if "terms" in tables and g not in terms:
            unverified.append(f"{names.get(g, g)}: not in the terms file; period, cap and restriction not checked")

    # over-spend per line and period
    for g in sorted(budget):
        t = terms.get(g) or {}
        for ln, slots in sorted(budget[g].items()):
            for s in slots:
                if not s:
                    continue
                var = s["var"] if s["var"] is not None else t.get("var")
                var = var if var is not None else (cli_var if cli_var is not None else default_var)
                limit = s["amount"] * (1 + var / Decimal(100))
                tag = f"{names[g]} / {names[(g, ln)]}" + (f" {s['label']}" if s["label"] else "")
                if s.get("_nobudget"):
                    fails.append(f"{tag}: spent {q(s['spent'])} in a period with no budget for this line")
                elif s["spent"] > limit:
                    over = s["spent"] - s["amount"]
                    share = (over / s["amount"] * 100) if s["amount"] else Decimal(100)
                    fails.append(f"{tag}: spent {q(s['spent'])} against budget {q(s['amount'])}, "
                                 f"{q(over)} over ({q(share)}%), allowed variance {var}%")
                elif s["spent"] > s["amount"]:
                    info.append(f"{tag}: spent {q(s['spent'])}, {q(s['spent'] - s['amount'])} over budget "
                                f"{q(s['amount'])} but within the allowed {var}%")
                elif s["spent"] < s["amount"]:
                    info.append(f"{tag}: under-spent, {q(s['spent'])} of {q(s['amount'])}")
                else:
                    fine.append(f"{tag}: spent exactly the budget {q(s['amount'])}")

    # restricted funds on lines outside the budget
    for (g, ln), amt in sorted(spent_by.items()):
        t = terms.get(g)
        tag = f"{names[g]} / {names[(g, ln)]}"
        if g not in budget:
            unverified.append(f"{names[g]}: spend of {q(amt)} on a grant with no budget rows")
        elif t is None or t.get("restricted", True):
            fails.append(f"{tag}: restricted funds used for a line not in the grant budget ({q(amt)})"
                         + ("" if t else "; treated as restricted because the terms say nothing"))
        else:
            warns.append(f"{tag}: {q(amt)} spent on a line not in the budget of an unrestricted grant")

    # indirect cost rate
    for g in sorted(set(budget) | grants_seen):
        t = terms.get(g)
        ind_budget = sum((s["amount"] for ln, ss in budget.get(g, {}).items() if (g, ln) in indirect_lines
                          for s in ss if s and not s.get("_nobudget")), Decimal(0))
        ind_spent = indirect_spent.get(g, Decimal(0))
        if not ind_budget and not ind_spent:
            fine.append(f"{names[g]}: no indirect costs budgeted or charged")
            continue
        if not t or t.get("cap") is None:
            if "terms" in tables and g in terms:
                unverified.append(f"{names[g]}: indirect costs present but the terms give no indirect_cap_pct")
            continue
        excluded = {key(x) for x in args.base_exclude} | t["exclude"]
        base = sum((v for ln, v in direct_base.get(g, {}).items() if ln not in excluded), Decimal(0))
        bbase = sum((s["amount"] for ln, ss in budget.get(g, {}).items()
                     if (g, ln) not in indirect_lines and ln not in excluded
                     for s in ss if s and not s.get("_nobudget")), Decimal(0))
        cap = t["cap"]
        for what, ind, b in (("charged", ind_spent, base), ("budgeted", ind_budget, bbase)):
            if not ind:
                continue
            if b <= 0:
                fails.append(f"{names[g]}: indirect {what} {q(ind)} with no direct cost base")
                continue
            rate = ind / b * 100
            line = f"{names[g]}: indirect {what} {q(ind)} on a direct base of {q(b)} = {q(rate)}%, cap {cap}%"
            (fails if rate > cap else fine).append(line + (" (above the cap)" if rate > cap else ""))

    for x in fine:
        print(f"  ok   {x}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: arithmetic against the budget and terms given; allowability of costs and the award terms "
          "themselves are not checked")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; this is not a pass")
        return 2
    print(f"RESULT pass: {rows_checked} spend rows within budget, period, restrictions and indirect cap")
    return 0


if __name__ == "__main__":
    sys.exit(main())
