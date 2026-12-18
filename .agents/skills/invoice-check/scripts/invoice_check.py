#!/usr/bin/env python3
"""Check invoices by arithmetic: numbering, line and total maths, tax at the stated rate, and due dates. Read-only.

  invoice_check.py invoices.csv                       one row per line item
  invoice_check.py invoices/                          a folder of .json invoices, one per file (or a list per file)
  invoice_check.py invoices.csv --rates rates.json --terms 30 --as-of 2026-12-10
  invoice_check.py invoices.csv --map number="Inv #" --map total="Amount due"

What it checks, per invoice:
  numbering   per series (the text before the trailing digits): gaps, duplicates, and numbers whose order
              does not follow the issue dates (a warning)
  lines       quantity x unit price = line total, rounded to --decimals
  subtotal    the sum of the line totals = the stated subtotal
  tax         each line's tax at its stated rate (a rate column, or a code looked up in --rates);
              the sum = the stated tax, rounded per line or on the total
  total       subtotal + tax - discount = the stated total
  dates       issue date present; due date present (or issue + --terms); due date not before the issue date
  fields      the fields in references/required-fields.json are present, one currency per invoice
Unpaid invoices past their due date on --as-of are listed for information; they do not fail the check.

It checks the arithmetic against the rate written on the invoice or in your rates file. It does not know
whether a rate is the legally right one for a product or a country. Not tax or legal advice.

Rates file (JSON): {"rates": {"TAX-A": {"percent": "10"}}} or {"TAX-A": 10}. Rate values are percentages:
"10" and "10%" both mean ten per cent. Dates are YYYY-MM-DD unless --date-format is given.
Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: number issue_date due_date seller buyer currency qty unit_price line_total tax_code tax_rate
line_tax subtotal tax_total discount total status.

Exit codes: 0 = pass, 1 = fail (a gap, duplicate, wrong total or tax, missing field, due before issue),
            2 = not verified (a rate it could not find, a field the maths needs is missing or unreadable)
                or blocked (no invoices, columns it cannot map). The last line printed is the result.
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
REQUIRED_FILE = HERE.parent / "references" / "required-fields.json"

ALIASES = {
    "number": ["invoice_number", "invoice_no", "invoice_num", "invoice", "number", "inv_no", "invoice_id", "no"],
    "issue_date": ["issue_date", "invoice_date", "date", "issued", "issued_on", "date_issued"],
    "due_date": ["due_date", "due", "due_on", "payment_due"],
    "seller": ["seller", "from", "supplier", "vendor", "issuer"],
    "buyer": ["buyer", "customer", "client", "bill_to", "to"],
    "currency": ["currency", "ccy", "curr"],
    "qty": ["qty", "quantity", "units", "hours"],
    "unit_price": ["unit_price", "price", "unit_cost", "rate_per_unit", "price_each"],
    "line_total": ["line_total", "amount", "line_amount", "net", "line_net"],
    "tax_code": ["tax_code", "vat_code", "gst_code", "tax_type"],
    "tax_rate": ["tax_rate", "tax_percent", "tax_pct", "vat_rate", "gst_rate", "tax_rate_percent"],
    "line_tax": ["line_tax", "tax_amount", "line_tax_amount"],
    "subtotal": ["subtotal", "sub_total", "net_total", "total_before_tax"],
    "tax_total": ["tax_total", "total_tax", "tax", "vat", "gst"],
    "discount": ["discount", "discount_total"],
    "total": ["total", "grand_total", "invoice_total", "amount_due", "total_due"],
    "status": ["status", "paid", "payment_status"],
}
LINE_FIELDS = ["qty", "unit_price", "line_total", "tax_code", "tax_rate", "line_tax"]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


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
    return -value if neg else value


def percent(text):
    if text is None or str(text).strip() == "":
        return None
    s = str(text).strip().rstrip("%").strip()
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(text)


class Inv:
    def __init__(self, number, source):
        self.number, self.source = number, source
        self.fields, self.lines, self.notes = {}, [], []


def map_headers(headers, mapping):
    """Return canonical -> actual header."""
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


def read_csv(path, mapping):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = map_headers(headers, mapping)
    invoices, order = {}, []
    for i, row in enumerate(rows, 2):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else None
        number = get("number")
        if not number:
            continue
        key = (number, get("issue_date") or "", get("buyer") or "")
        if key not in invoices:
            inv = Inv(number, f"{path.name} row {i}")
            for c in ALIASES:
                if c not in LINE_FIELDS:
                    inv.fields[c] = get(c)
            invoices[key] = inv
            order.append(key)
        inv = invoices[key]
        for c in ALIASES:
            if c in LINE_FIELDS or c in ("number",):
                continue
            v = get(c)
            if v and inv.fields.get(c) and v != inv.fields[c] and c in ("subtotal", "tax_total", "total", "discount", "due_date", "seller"):
                inv.notes.append(f"rows disagree on {c} ({inv.fields[c]} vs {v} at row {i}); the first was used")
            if c == "currency" and v and inv.fields.get(c) and v != inv.fields[c]:
                inv.fields.setdefault("_currencies", set()).update({v, inv.fields[c]})
        inv.lines.append({c: get(c) for c in LINE_FIELDS} | {"_row": i})
    return [invoices[k] for k in order], headers, cols


def read_json_folder(folder, mapping):
    invoices, seen_keys = [], set()
    files = sorted(folder.glob("*.json"))
    bad = []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            bad.append(f"{f.name}: {exc}")
            continue
        items = data if isinstance(data, list) else [data]
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                bad.append(f"{f.name}: item {idx} is not an object")
                continue
            cols = map_headers(list(item.keys()), mapping)
            seen_keys.update(item.keys())
            number = str(item.get(cols["number"], "")).strip() if "number" in cols else ""
            if not number:
                bad.append(f"{f.name}: invoice without a number")
                continue
            inv = Inv(number, f.name + (f" item {idx}" if len(items) > 1 else ""))
            for c in ALIASES:
                if c not in LINE_FIELDS and c in cols:
                    v = item.get(cols[c])
                    inv.fields[c] = None if v is None else str(v).strip()
            lines = item.get("lines") or item.get("items") or item.get("line_items") or []
            for n, line in enumerate(lines, 1):
                if not isinstance(line, dict):
                    continue
                lc = map_headers(list(line.keys()), mapping)
                inv.lines.append({c: (None if line.get(lc[c]) is None else str(line.get(lc[c])).strip()) if c in lc else None
                                  for c in LINE_FIELDS} | {"_row": n})
            invoices.append(inv)
    return invoices, sorted(seen_keys), bad


def load_rates(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    table = data.get("rates", data) if isinstance(data, dict) else {}
    rates = {}
    for code, val in table.items():
        if isinstance(val, dict):
            val = val.get("percent", val.get("rate"))
        if val is None:
            continue
        rates[str(code).strip().upper()] = percent(val)
    return rates


def parse_date(text, fmt):
    if not text:
        return None
    try:
        return datetime.datetime.strptime(text.strip()[:10] if fmt == "%Y-%m-%d" else text.strip(), fmt).date()
    except ValueError:
        raise ValueError(text)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="a CSV of invoice lines, or a folder of .json invoices")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--rates", help="JSON file of tax codes and their percentages")
    p.add_argument("--terms", type=int, help="payment terms in days: due date = issue date + terms")
    p.add_argument("--as-of", help="date for the overdue list (default today), YYYY-MM-DD")
    p.add_argument("--decimals", type=int, default=2, help="decimals amounts are rounded to (default 2)")
    p.add_argument("--tolerance", help="largest difference accepted as rounding (default one unit of the last decimal)")
    p.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the dates (default %%Y-%%m-%%d)")
    args = p.parse_args()

    src = pathlib.Path(args.source)
    if not src.exists():
        print(f"blocked: {src} does not exist")
        return 2
    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = m.split("=", 1)
        if k.strip() not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(ALIASES)}")
            return 2
        mapping[k.strip()] = v.strip()

    unit = Decimal(1).scaleb(-args.decimals)
    tol = Decimal(args.tolerance) if args.tolerance else unit
    q = lambda d: d.quantize(unit, rounding=ROUND_HALF_UP)
    try:
        as_of = datetime.date.fromisoformat(args.as_of) if args.as_of else datetime.date.today()
    except ValueError:
        print(f"blocked: --as-of {args.as_of!r} is not YYYY-MM-DD")
        return 2

    rates = {}
    if args.rates:
        try:
            rates = load_rates(args.rates)
        except (OSError, ValueError, AttributeError) as exc:
            print(f"blocked: cannot read the rates file {args.rates}: {exc}")
            return 2
    try:
        required = json.loads(REQUIRED_FILE.read_text(encoding="utf-8"))["fields"]["value"]
    except (OSError, ValueError, KeyError):
        required = ["number", "issue_date", "seller", "buyer", "currency", "total"]

    read_problems = []
    if src.is_dir():
        invoices, seen, read_problems = read_json_folder(src, mapping)
        cols_seen = set()
        for inv in invoices:
            cols_seen.update(k for k, v in inv.fields.items() if v is not None)
            for ln in inv.lines:
                cols_seen.update(k for k, v in ln.items() if v is not None and k != "_row")
        headers = seen
    else:
        try:
            invoices, headers, cols = read_csv(src, mapping)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read {src}: {exc}")
            return 2
        cols_seen = set(cols)
        if "number" not in cols:
            print(f"columns seen: {', '.join(headers) or '(none)'}")
            print("blocked: no invoice number column found; name it with --map number=<header>")
            return 2
    has_amounts = cols_seen & {"line_total", "qty", "unit_price", "total"}
    if not invoices:
        for r in read_problems:
            print(f"could not read: {r}")
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no invoices found in {src}")
        return 2
    if not has_amounts:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print("blocked: no amount columns found (line total, quantity and unit price, or total); name them with --map")
        return 2

    print(f"invoice check: {len(invoices)} invoices from {src}")
    print(f"rounding: {args.decimals} decimals, tolerance {tol}; rates: {args.rates or 'the rate written on each line'}")
    fails, unverified, warns, info, fine = [], [], [], [], []
    for r in read_problems:
        unverified.append(f"could not read {r}")

    # --- numbering per series ---
    series, numbering_bad = {}, set()
    for inv in invoices:
        m = re.match(r"^(.*?)(\d+)$", inv.number)
        if not m:
            warns.append(f"{inv.number}: number has no trailing digits, so its sequence is not checked")
            continue
        series.setdefault(m.group(1), []).append((int(m.group(2)), len(m.group(2)), inv))
    for prefix, items in series.items():
        counts = {}
        for n, w, inv in items:
            counts.setdefault(n, []).append(inv)
        width = max(w for _, w, _ in items)
        label = lambda n: f"{prefix}{str(n).zfill(width)}"
        for n, invs in sorted(counts.items()):
            if len(invs) > 1:
                numbering_bad.update(id(i) for i in invs)
                fails.append(f"{label(n)}: duplicate number, used {len(invs)} times ({'; '.join(i.source for i in invs)})")
        nums = sorted(counts)
        missing = [n for n in range(nums[0], nums[-1] + 1) if n not in counts]
        if missing:
            shown = ", ".join(label(n) for n in missing[:20]) + (" ..." if len(missing) > 20 else "")
            fails.append(f"series '{prefix}': {len(missing)} missing number(s) between {label(nums[0])} and {label(nums[-1])}: {shown}")
        else:
            fine.append(f"series '{prefix}': {label(nums[0])} to {label(nums[-1])}, no gaps")
        dated = []
        for n, w, inv in items:
            try:
                d = parse_date(inv.fields.get("issue_date"), args.date_format)
            except ValueError:
                d = None
            if d:
                dated.append((n, d, inv))
        dated.sort(key=lambda t: t[0])
        for (n1, d1, _), (n2, d2, inv2) in zip(dated, dated[1:]):
            if d2 < d1:
                warns.append(f"{inv2.number}: issued {d2} but {label(n1)} before it was issued {d1}; numbers do not follow the dates")

    # --- per invoice ---
    clean = 0
    for inv in invoices:
        f = inv.fields
        tag = inv.number
        bad, nv = [], []
        for note in inv.notes:
            warns.append(f"{tag}: {note}")
        missing = [c for c in required if c != "total" and not f.get(c)]
        if missing:
            bad.append(f"missing {', '.join(missing)}")
        if f.get("_currencies"):
            bad.append(f"more than one currency: {', '.join(sorted(f['_currencies']))}")
        if not inv.lines:
            nv.append("no line items")
        # lines
        line_sum, tax_line_rounded, tax_unrounded = Decimal(0), Decimal(0), Decimal(0)
        tax_ok = True
        for ln in inv.lines:
            r = ln["_row"]
            where = f"line {r}" if src.is_dir() else f"row {r}"
            try:
                qty, price, stated = money(ln.get("qty")), money(ln.get("unit_price")), money(ln.get("line_total"))
            except ValueError as exc:
                nv.append(f"{where}: unreadable amount {exc}")
                tax_ok = False
                continue
            if qty is not None and price is not None:
                computed = q(qty * price)
                if stated is not None:
                    diff = abs(stated - computed)
                    if diff > tol:
                        bad.append(f"{where}: {qty} x {price} = {computed}, but the line says {stated} (off by {q(diff)})")
                    elif diff:
                        info.append(f"{tag} {where}: line total {stated} vs {computed}, a rounding difference within {tol}")
                amount = stated if stated is not None else computed
            elif stated is not None:
                amount = stated
                if qty is None and price is None:
                    pass
                else:
                    nv.append(f"{where}: quantity or unit price missing, line total {stated} not checked")
            else:
                nv.append(f"{where}: no line total and no quantity x price")
                tax_ok = False
                continue
            line_sum += amount
            # tax
            rate = None
            try:
                rate = percent(ln.get("tax_rate"))
            except ValueError as exc:
                nv.append(f"{where}: unreadable tax rate {exc}")
                tax_ok = False
                continue
            code = (ln.get("tax_code") or "").strip().upper()
            if code:
                if code in rates:
                    if rate is not None and rate != rates[code]:
                        bad.append(f"{where}: tax code {code} is {rates[code]}% in the rates file but the line says {rate}%")
                    rate = rates[code] if rate is None else rate
                elif rate is None:
                    nv.append(f"{where}: tax code {code} has no rate (not on the line, not in {args.rates or 'a rates file'})")
                    tax_ok = False
                    continue
            if rate is None:
                if f.get("tax_total") not in (None, "") or ln.get("line_tax"):
                    nv.append(f"{where}: no tax rate or code, so its tax is not checked")
                    tax_ok = False
                continue
            exact = amount * rate / Decimal(100)
            tax_unrounded += exact
            tax_line_rounded += q(exact)
            try:
                lt = money(ln.get("line_tax"))
            except ValueError as exc:
                nv.append(f"{where}: unreadable line tax {exc}")
                continue
            if lt is not None and abs(lt - q(exact)) > tol:
                bad.append(f"{where}: tax at {rate}% on {amount} is {q(exact)}, but the line says {lt}")
        # invoice totals
        try:
            st_sub, st_tax, st_disc, st_total = (money(f.get(c)) for c in ("subtotal", "tax_total", "discount", "total"))
        except ValueError as exc:
            nv.append(f"unreadable invoice amount {exc}")
            st_sub = st_tax = st_disc = st_total = None
        if inv.lines and not any("no line total" in x or "unreadable amount" in x for x in nv):
            if st_sub is not None and abs(st_sub - line_sum) > tol:
                bad.append(f"subtotal says {st_sub}, the lines add up to {q(line_sum)}")
        sub = st_sub if st_sub is not None else line_sum
        tax_used = None
        if tax_ok and inv.lines:
            if st_tax is not None:
                if abs(st_tax - tax_line_rounded) <= tol or abs(st_tax - q(tax_unrounded)) <= tol:
                    tax_used = st_tax
                else:
                    bad.append(f"tax says {st_tax}, the stated rates give {q(tax_line_rounded)}"
                               + (f" (or {q(tax_unrounded)} rounded on the total)" if q(tax_unrounded) != q(tax_line_rounded) else ""))
                    tax_used = st_tax
            else:
                tax_used = q(tax_line_rounded)
        elif st_tax is not None:
            tax_used = st_tax
        if st_total is None:
            nv.append("no stated total")
        elif tax_used is not None:
            expect = q(sub + tax_used - (st_disc or 0))
            if abs(st_total - expect) > tol:
                bad.append(f"total says {st_total}, but subtotal {q(sub)} + tax {q(tax_used)}"
                           + (f" - discount {q(st_disc)}" if st_disc else "") + f" = {expect}")
        else:
            nv.append("total not checked: the tax could not be worked out")
        # dates
        issue = due = None
        try:
            issue = parse_date(f.get("issue_date"), args.date_format)
        except ValueError as exc:
            nv.append(f"unreadable issue date {exc}")
        try:
            due = parse_date(f.get("due_date"), args.date_format)
        except ValueError as exc:
            nv.append(f"unreadable due date {exc}")
            due = "?"
        if due is None and issue:
            if args.terms is not None:
                due = issue + datetime.timedelta(days=args.terms)
                info.append(f"{tag}: no due date on the invoice; issue + {args.terms} days = {due}")
            else:
                bad.append("no due date, and no --terms to work one out")
        if isinstance(due, datetime.date) and issue:
            if due < issue:
                bad.append(f"due date {due} is before the issue date {issue}")
            elif args.terms is not None and f.get("due_date") and due != issue + datetime.timedelta(days=args.terms):
                warns.append(f"{tag}: due {due} is not issue + {args.terms} days ({issue + datetime.timedelta(days=args.terms)})")
            status = (f.get("status") or "").strip().lower()
            if due < as_of and status not in ("paid", "yes", "true", "settled", "void", "cancelled", "canceled"):
                info.append(f"{tag}: overdue on {as_of} (due {due}, status {status or 'not given'})")
        for b in bad:
            fails.append(f"{tag}: {b}")
        for n in nv:
            unverified.append(f"{tag}: {n}")
        if not bad and not nv and id(inv) not in numbering_bad:
            clean += 1

    print(f"checked and fine: {clean} of {len(invoices)} invoices")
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
    print("note: the tax maths is checked against the stated rates only; whether a rate is legally right is not checked")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those invoices are not a pass")
        return 2
    print(f"RESULT pass: {len(invoices)} invoices, numbering, maths and dates check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
