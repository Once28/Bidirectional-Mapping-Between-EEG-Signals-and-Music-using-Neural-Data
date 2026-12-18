#!/usr/bin/env python3
"""Reconcile ad spend per platform, campaign and month: platform exports vs invoices vs the budget plan. Read-only.

  ad_spend_reconcile.py --spend spend.csv --invoices invoices.csv --budget budget.csv
  ad_spend_reconcile.py --spend google=google-ads.csv --spend meta=meta.csv --invoices inv.csv
  ad_spend_reconcile.py --spend spend.csv --budget plan.csv --from 2026-10 --to 2026-11
  ad_spend_reconcile.py --spend spend.csv --invoices inv.csv --map amount="Cost (USD)" --out recon.csv

Inputs (CSV, one row per line; columns found by common names, or named with --map canonical=header):
  --spend     platform exports: platform, campaign, month or date, spend. Repeatable. PLATFORM=PATH sets the
              platform for a file that has no platform column (a single-platform export).
  --invoices  agency or platform invoice lines: invoice number, platform, campaign, month or date, amount.
              A line with an empty campaign is an account-level line: that platform and month is then
              reconciled as a whole (all its campaigns summed) instead of campaign by campaign.
  --budget    the budget plan: platform, campaign, month, budget.
At least one of --invoices and --budget is needed. A source that is not given is reported as not checked.

What it checks, per platform + campaign + month (the key):
  match       export spend = invoiced amount, within the tolerance in references/thresholds.json
              (the larger of an absolute amount and a percent of the export spend)
  unmatched   an invoice line whose key has no export spend at all             -> fail
  not billed  export spend whose key has no invoice line                       -> fail
  duplicate   the same invoice number, key and amount twice; counted once      -> fail
  budget      export spend (or the invoiced amount where there is no export) above budget by more than
              the over-budget percent                                         -> fail
  no budget   spend on a key with no budget line                              -> not verified
  currency    one key in two currencies; no conversion is done                -> not verified
  unreadable  an amount or month it cannot read                               -> not verified
Platform names are matched through references/platform-aliases.json (an example list: add your own), and
campaign names ignoring case and spaces; each such match is printed as a WARN so the spelling can be fixed.

This is arithmetic on the user's own files. It is not accounting or audit advice; a qualified person signs off.

Exit codes: 0 = pass, 1 = fail (a mismatch, an unmatched or duplicate invoice line, unbilled spend, a campaign
            over budget), 2 = not verified (no budget line, mixed currencies, unreadable values, a source not
            given) or blocked (a file missing, no rows, columns it cannot map). The last line printed is the result.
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
REFS = HERE.parent / "references"

ALIASES = {
    "platform": ["platform", "channel", "network", "ad_platform", "source", "publisher"],
    "campaign": ["campaign", "campaign_name", "campaign_title"],
    "month": ["month", "service_month", "period", "billing_month", "spend_month"],
    "date": ["date", "day", "service_date", "invoice_date", "reporting_starts", "start_date"],
    "amount": ["spend", "amount_spent", "cost", "amount", "invoiced", "net", "net_amount", "budget", "planned",
               "planned_budget", "total"],
    "invoice_number": ["invoice_number", "invoice_no", "invoice", "invoice_id", "inv_no", "number"],
    "currency": ["currency", "ccy", "currency_code"],
}
# Amount column names per kind, in order. A spend export often also has a Budget column and a plan an
# Actual or Spend column, so each kind only looks for its own names. A trailing currency code is allowed
# ("Amount spent (USD)" -> amount_spent_usd).
AMOUNT_NAMES = {
    "spend": ["spend", "amount_spent", "cost", "amount"],
    "invoices": ["amount", "invoiced", "net", "net_amount", "total", "spend", "cost"],
    "budget": ["budget", "planned", "planned_budget", "plan", "amount"],
}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def squash(text):
    return re.sub(r"\s+", " ", str(text or "").strip()).lower()


def money(text):
    """Parse an amount; None if empty, ValueError if unreadable."""
    if text is None:
        return None
    s = str(text).strip()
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


def month_of(month_text, date_text):
    """YYYY-MM from a month column (YYYY-MM, YYYY-MM-DD, YYYY/MM) or a date column; ValueError if unreadable."""
    for text in (month_text, date_text):
        if text is None or str(text).strip() == "":
            continue
        s = str(text).strip()
        m = re.match(r"^(\d{4})[-/](\d{1,2})(?:[-/](\d{1,2}))?", s)
        if not m:
            raise ValueError(s)
        y, mo = int(m.group(1)), int(m.group(2))
        try:
            datetime.date(y, mo, int(m.group(3) or 1))
        except ValueError:
            raise ValueError(s)
        return f"{y:04d}-{mo:02d}"
    return None


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def map_headers(headers, mapping, kind):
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
        if canon == "amount":
            names = AMOUNT_NAMES[kind]
        for n in names:
            hits = [normed[n]] if n in normed else []
            if canon == "amount" and not hits:
                hits = [h for k, h in normed.items() if re.fullmatch(re.escape(n) + r"_[a-z]{3}", k)]
            hits = [h for h in hits if h not in found.values()]
            if hits:
                found[canon] = hits[0]
                break
    return found


class Book:
    """Rows of one kind (spend, invoice, budget) after reading."""

    def __init__(self, kind):
        self.kind = kind
        self.rows = []          # dicts: platform, campaign, month, amount, currency, invoice, where
        self.unreadable = []    # text
        self.files = []


def read_source(kind, spec, mapping, aliases, book):
    """Read one CSV into book. Returns a blocked message or None."""
    platform_fixed = None
    path_text = spec
    if "=" in spec and not pathlib.Path(spec).exists():
        platform_fixed, path_text = spec.split("=", 1)
        platform_fixed = platform_fixed.strip()
    path = pathlib.Path(path_text)
    if not path.is_file():
        return f"--{kind} {path} does not exist or is not a file"
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return f"cannot read {path}: {exc}"
    cols = map_headers(headers, mapping, kind)
    seen = ", ".join(headers) or "(none)"
    need = ["amount"]
    if "platform" not in cols and not platform_fixed:
        print(f"columns seen in {path.name}: {seen}")
        return (f"no platform column in {path.name}; name it with --map platform=<header>, "
                f"or give the file as PLATFORM={path}")
    if "month" not in cols and "date" not in cols:
        need.append("month or date")
    if "amount" in cols:
        need.remove("amount")
    if kind == "invoices" and "invoice_number" not in cols:
        need.append("invoice_number")
    if need:
        print(f"columns seen in {path.name}: {seen}")
        return f"no {' / '.join(need)} column in {path.name}; name it with --map <canonical>=<header>"
    book.files.append(path)
    count = 0
    for i, row in enumerate(rows, 2):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else ""
        if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
            continue
        where = f"{path.name} row {i}"
        plat_raw = get("platform") or platform_fixed or ""
        if not plat_raw:
            book.unreadable.append(f"{where}: no platform")
            continue
        try:
            amount = money(get("amount"))
        except ValueError:
            book.unreadable.append(f"{where}: unreadable amount {get('amount')!r}")
            continue
        if amount is None:
            book.unreadable.append(f"{where}: empty amount")
            continue
        try:
            month = month_of(get("month"), get("date"))
        except ValueError as exc:
            book.unreadable.append(f"{where}: unreadable month or date {str(exc)!r}")
            continue
        if month is None:
            book.unreadable.append(f"{where}: no month or date")
            continue
        book.rows.append({
            "platform_raw": plat_raw, "platform": aliases.get(squash(plat_raw), squash(plat_raw)),
            "campaign_raw": get("campaign"), "campaign": squash(get("campaign")),
            "month": month, "amount": amount, "currency": get("currency").upper(),
            "invoice": get("invoice_number"), "where": where,
        })
        count += 1
    if count == 0 and not book.unreadable:
        return f"no rows in {path.name}"
    return None


def load_aliases(path, warns):
    table = {}
    if not path.exists():
        warns.append(f"no platform alias file at {path}; platforms are matched by exact name only")
        return table
    data = load_json(path)
    entries = data.get("platforms", {}) if isinstance(data, dict) else {}
    for canon, entry in entries.items():
        names = entry.get("value", []) if isinstance(entry, dict) else entry
        table[squash(canon)] = squash(canon)
        for n in names:
            table[squash(n)] = squash(canon)
    return table


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--spend", action="append", default=[], metavar="[PLATFORM=]CSV",
                   help="platform spend export (repeatable)")
    p.add_argument("--invoices", action="append", default=[], metavar="CSV", help="invoice lines (repeatable)")
    p.add_argument("--budget", action="append", default=[], metavar="CSV", help="budget plan (repeatable)")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER",
                   help="name a column (repeatable); canonical: " + " ".join(ALIASES))
    p.add_argument("--from", dest="start", metavar="YYYY-MM", help="first month to reconcile")
    p.add_argument("--to", dest="end", metavar="YYYY-MM", help="last month to reconcile")
    p.add_argument("--tolerance", help="absolute difference accepted between export and invoice (default from references)")
    p.add_argument("--tolerance-pct", help="percent of export spend accepted as a difference (default from references)")
    p.add_argument("--over-pct", help="percent above budget still accepted (default from references)")
    p.add_argument("--thresholds", default=str(REFS / "thresholds.json"), help="thresholds file")
    p.add_argument("--aliases", default=str(REFS / "platform-aliases.json"), help="platform alias file")
    p.add_argument("--out", help="write the per-key table to this NEW CSV file (refuses to overwrite)")
    args = p.parse_args()

    if not args.spend:
        print("blocked: no --spend export given; the platform export is what the invoices and budget are checked against")
        return 2
    if not args.invoices and not args.budget:
        print("blocked: give --invoices, --budget or both; there is nothing to reconcile the spend against")
        return 2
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
    for flag in (args.start, args.end):
        if flag and not re.match(r"^\d{4}-\d{2}$", flag):
            print(f"blocked: month {flag!r} is not YYYY-MM")
            return 2
    if args.out and pathlib.Path(args.out).exists():
        print(f"blocked: {args.out} exists; this script never overwrites a file, pick a new name")
        return 2

    warns, infos, fails, unverified = [], [], [], []
    try:
        th = load_json(pathlib.Path(args.thresholds))
        aliases = load_aliases(pathlib.Path(args.aliases), warns)
    except (OSError, ValueError, AttributeError) as exc:
        print(f"blocked: cannot read a references file: {exc}")
        return 2
    try:
        tol_abs = Decimal(args.tolerance) if args.tolerance else Decimal(str(th["match_tolerance_abs"]["value"]))
        tol_pct = Decimal(args.tolerance_pct) if args.tolerance_pct else Decimal(str(th["match_tolerance_pct"]["value"]))
        over_pct = Decimal(args.over_pct) if args.over_pct else Decimal(str(th["over_budget_pct"]["value"]))
    except (KeyError, InvalidOperation, TypeError) as exc:
        print(f"blocked: a tolerance is missing or not a number: {exc}")
        return 2
    for key in ("match_tolerance_abs", "match_tolerance_pct", "over_budget_pct"):
        if not th.get(key, {}).get("verified", False):
            infos.append(f"{key} = {th[key]['value']} {th[key].get('unit', '')} from {pathlib.Path(args.thresholds).name}, "
                         f"checked {th[key].get('checked', '?')}, not verified; set your own if it differs")

    books = {k: Book(k) for k in ("spend", "invoices", "budget")}
    for kind, specs in (("spend", args.spend), ("invoices", args.invoices), ("budget", args.budget)):
        for spec in specs:
            msg = read_source(kind, spec, mapping, aliases, books[kind])
            if msg:
                print(f"blocked: {msg}")
                return 2

    def in_range(month):
        return (not args.start or month >= args.start) and (not args.end or month <= args.end)

    for b in books.values():
        b.rows = [r for r in b.rows if in_range(r["month"])]
        for u in b.unreadable:
            unverified.append(f"{b.kind}: {u}")
    if not books["spend"].rows:
        print("blocked: no spend rows in the months asked for")
        return 2

    # spelling notes: one raw spelling vs another for the same normalised name
    spellings = {}
    for b in books.values():
        for r in b.rows:
            spellings.setdefault(("platform", r["platform"]), set()).add(r["platform_raw"])
            if r["campaign_raw"]:
                spellings.setdefault(("campaign", r["campaign"]), set()).add(r["campaign_raw"])
    for (what, _), raws in sorted(spellings.items()):
        if len(raws) > 1:
            warns.append(f"{what} spelled more than one way, matched as one: {' / '.join(sorted(raws))}")

    names = {}
    for b in books.values():
        for r in b.rows:
            names.setdefault(("p", r["platform"]), r["platform_raw"])
            if r["campaign_raw"]:
                names.setdefault(("c", r["campaign"]), r["campaign_raw"])

    def label(r):
        return (r["platform"], r["campaign"], r["month"])

    def show(key):
        plat, camp, month = key
        return f"{names.get(('p', plat), plat)} / {names.get(('c', camp), camp) if camp else '(account level)'} / {month}"

    # duplicates in invoices: counted once
    seen_lines, inv_rows = {}, []
    for r in books["invoices"].rows:
        k = (r["invoice"], label(r), r["amount"])
        if k in seen_lines:
            fails.append(f"duplicate invoice line: {r['invoice']} {show(label(r))} {r['amount']} at {r['where']} "
                         f"repeats {seen_lines[k]}; counted once")
            continue
        seen_lines[k] = r["where"]
        inv_rows.append(r)

    # platform-months reconciled as a whole because an invoice line has no campaign
    whole = {(r["platform"], r["month"]) for r in inv_rows if not r["campaign"]}

    def recon_key(r):
        if (r["platform"], r["month"]) in whole:
            return (r["platform"], "", r["month"])
        return label(r)

    def total(rows, keyf):
        sums, cur = {}, {}
        for r in rows:
            k = keyf(r)
            sums[k] = sums.get(k, Decimal(0)) + r["amount"]
            if r["currency"]:
                cur.setdefault(k, set()).add(r["currency"])
        return sums, cur

    spend_r, spend_cur = total(books["spend"].rows, recon_key)
    inv_r, inv_cur = total(inv_rows, recon_key)
    spend_c, spend_cur_c = total(books["spend"].rows, label)
    inv_c, inv_cur_c = total(inv_rows, label)
    bud, bud_cur = total(books["budget"].rows, label)

    q = lambda d: d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    table = []
    matched = 0
    if args.invoices:
        for key in sorted(set(spend_r) | set(inv_r)):
            curs = spend_cur.get(key, set()) | inv_cur.get(key, set())
            s, i = spend_r.get(key), inv_r.get(key)
            if len(curs) > 1:
                unverified.append(f"{show(key)}: currencies {' and '.join(sorted(curs))}; no conversion is done")
                continue
            if s is None:
                lines = [r for r in inv_rows if recon_key(r) == key]
                for r in lines:
                    fails.append(f"unmatched invoice line: {r['invoice']} {show(key)} {r['amount']} ({r['where']}) "
                                 f"has no spend in the export")
                table.append((key, None, i, "unmatched invoice"))
                continue
            if i is None:
                fails.append(f"not billed: {show(key)} export spend {s} has no invoice line")
                table.append((key, s, None, "not billed"))
                continue
            diff = i - s
            allowed = max(tol_abs, q(abs(s) * tol_pct / 100))
            if abs(diff) > allowed:
                side = "more" if diff > 0 else "less"
                fails.append(f"mismatch: {show(key)} invoiced {i}, export {s}: invoiced {abs(diff)} {side} "
                             f"(allowed {allowed})")
                table.append((key, s, i, "mismatch"))
            else:
                matched += 1
                if diff:
                    infos.append(f"{show(key)}: invoiced {i}, export {s}, difference {diff} within {allowed}")
                table.append((key, s, i, "match"))
        for plat, month in sorted(whole):
            infos.append(f"{names.get(('p', plat), plat)} / {month}: an invoice line has no campaign, so this platform-month was "
                         f"reconciled as a whole")
    else:
        unverified.append("invoices: no --invoices given; spend was not reconciled against any invoice")

    over = 0
    if args.budget:
        for key in sorted(set(spend_c) | set(inv_c)):
            spent = spend_c.get(key, inv_c.get(key))
            basis = "export" if key in spend_c else "invoiced"
            if not key[1]:
                continue  # account-level invoice lines have no campaign budget
            curs = (spend_cur_c.get(key, set()) if key in spend_c else inv_cur_c.get(key, set())) | bud_cur.get(key, set())
            if key not in bud:
                unverified.append(f"no budget line: {show(key)} spend {spent} ({basis})")
                continue
            if len(curs) > 1:
                unverified.append(f"{show(key)}: budget and spend in {' and '.join(sorted(curs))}; no conversion is done")
                continue
            limit = bud[key] + q(bud[key] * over_pct / 100)
            if spent > limit:
                over += 1
                pct = q((spent - bud[key]) / bud[key] * 100) if bud[key] else None
                fails.append(f"over budget: {show(key)} spend {spent} ({basis}) vs budget {bud[key]}: "
                             f"{spent - bud[key]} over" + (f" ({pct}%)" if pct is not None else ""))
        for key in sorted(set(bud) - set(spend_c) - set(inv_c)):
            infos.append(f"budget with no spend: {show(key)} budget {bud[key]}")
    else:
        unverified.append("budget: no --budget given; over-budget campaigns were not checked")

    print("ad spend reconcile")
    for b in books.values():
        if b.files:
            print(f"  {b.kind}: {len(b.rows)} rows from {', '.join(f.name for f in b.files)}")
    months = sorted({r['month'] for r in books['spend'].rows})
    print(f"  months: {months[0]} to {months[-1]}" if months else "  months: none")
    print(f"  tolerance: the larger of {tol_abs} and {tol_pct}% of export spend; over budget above {over_pct}%")
    if args.invoices:
        print(f"keys reconciled against invoices: {len(table)}; matching: {matched}")
    if args.budget:
        print(f"campaign-months over budget: {over}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in infos:
        print(f"INFO {x}")
    print("note: arithmetic on your own files only; not accounting or audit advice, a qualified person signs off")

    if args.out:
        out = pathlib.Path(args.out)
        try:
            with open(out, "x", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["platform", "campaign", "month", "export_spend", "invoiced", "budget", "status"])
                for key, s, i, status in table:
                    w.writerow([key[0], key[1], key[2], s if s is not None else "", i if i is not None else "",
                                bud.get(key, ""), status])
            print(f"wrote {out}")
        except FileExistsError:
            print(f"blocked: {out} exists; this script never overwrites a file")
            return 2

    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; they are not a pass")
        return 2
    print("RESULT pass: spend, invoices and budget reconcile for every platform, campaign and month")
    return 0


if __name__ == "__main__":
    sys.exit(main())
