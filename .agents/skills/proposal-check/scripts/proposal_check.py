#!/usr/bin/env python3
"""Check a sales quote or proposal against the price list, by arithmetic. Read-only.

  proposal_check.py quote.csv --price-list prices.csv          one row per line item
  proposal_check.py quote.json --price-list prices.csv         {"quote_number": ..., "lines": [...]} or a list of quotes
  proposal_check.py proposal.md --price-list prices.csv        a pipe table of lines plus "Valid until:" style lines
  proposal_check.py quote.csv --price-list prices.csv --approved-discount 25 --as-of 2026-12-10

What it checks, per quote:
  price list   every SKU on a line is on the price list
  price        the unit price after the line discount equals the list price, or the discount stays within the
               SKU's max discount or above its floor price. --max-discount N sets a limit for SKUs that have none.
               --approved-discount N accepts discounts up to N% as signed off, and says so.
  lines        qty x unit price x (1 - discount%) = line total, rounded to --decimals
  totals       sum of lines = subtotal; subtotal - quote discount = taxable; taxable x tax rate = tax;
               taxable + tax = total
  dates        valid-until (expiry) present, after the issue date, and not passed on --as-of
  terms        payment terms present
  currency     the quote currency matches the price list currency of every SKU

Price list CSV columns: sku, name, list_price, currency, and optionally floor_price and max_discount_percent.

A discount below list price with no limit known (no max, no floor, no --max-discount, not approved) is not verified.
A unit price above list price is a warning. It checks arithmetic and the price list you give. It is not legal advice
and does not review contract terms.

Markdown proposals: the first pipe table whose header has sku (or item) and qty is read as the lines. Lines such as
"Quote number: Q-1001", "Customer: ...", "Issue date: 2026-12-01", "Valid until: 2027-01-15", "Payment terms: Net 30",
"Currency: USD", "Subtotal: ...", "Discount: ...", "Tax rate: 10%", "Tax: ...", "Total: ..." give the other fields.

Columns are found by common names; --map canonical=header (repeatable) names one the script missed. Canonical names:
quote_number customer issue_date valid_until currency payment_terms sku qty unit_price discount_percent line_total
subtotal discount_total tax_rate tax_total total.

Exit codes: 0 = pass, 1 = fail (SKU not listed, price or discount out of bounds, wrong maths, expired or missing
            expiry, missing payment terms, currency mismatch),
            2 = not verified (a value it could not read, a discount with no known limit) or blocked (no lines,
                no price list, mixed currencies without --currency). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ALIASES = {
    "quote_number": ["quote_number", "quote_no", "quote", "quote_id", "proposal_number", "proposal", "number"],
    "customer": ["customer", "client", "buyer", "account", "prepared_for", "to"],
    "issue_date": ["issue_date", "date", "quote_date", "issued", "created"],
    "valid_until": ["valid_until", "expiry", "expires", "expiry_date", "expiration_date", "valid_through", "expires_on"],
    "currency": ["currency", "ccy", "curr"],
    "payment_terms": ["payment_terms", "terms", "payment"],
    "sku": ["sku", "item_code", "product_code", "code", "item", "product"],
    "qty": ["qty", "quantity", "units", "seats", "licences", "licenses"],
    "unit_price": ["unit_price", "price", "list", "price_each", "rate"],
    "discount_percent": ["discount_percent", "discount_pct", "line_discount", "disc", "disc_percent", "discount"],
    "line_total": ["line_total", "amount", "line_amount", "net", "extended_price"],
    "subtotal": ["subtotal", "sub_total"],
    "discount_total": ["discount_total", "quote_discount", "total_discount", "order_discount"],
    "tax_rate": ["tax_rate", "tax_percent", "vat_rate", "gst_rate"],
    "tax_total": ["tax_total", "tax", "vat", "gst"],
    "total": ["total", "grand_total", "total_due", "amount_due"],
}
LINE_FIELDS = ["sku", "qty", "unit_price", "discount_percent", "line_total"]
PRICE_ALIASES = {
    "sku": ["sku", "item_code", "product_code", "code"],
    "name": ["name", "product", "description", "item"],
    "list_price": ["list_price", "price", "unit_price", "list"],
    "currency": ["currency", "ccy"],
    "floor_price": ["floor_price", "floor", "minimum_price", "min_price"],
    "max_discount_percent": ["max_discount_percent", "max_discount", "max_disc", "discount_limit"],
}
MD_KEYS = {
    "quote_number": ["quote number", "quote no", "quote", "proposal number", "proposal"],
    "customer": ["customer", "client", "prepared for"],
    "issue_date": ["issue date", "date", "quote date", "issued"],
    "valid_until": ["valid until", "expiry", "expires", "expiry date", "valid through"],
    "payment_terms": ["payment terms", "terms"],
    "currency": ["currency"],
    "subtotal": ["subtotal", "sub total"],
    "discount_total": ["discount", "quote discount"],
    "tax_rate": ["tax rate", "vat rate", "gst rate"],
    "tax_total": ["tax", "vat", "gst"],
    "total": ["total", "grand total", "total due"],
}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def amount(text):
    """Parse an amount or percent; None if empty, ValueError if unreadable."""
    if text is None:
        return None
    s = str(text).strip()
    if s == "":
        return None
    s = s.rstrip("%").strip()
    s = re.sub(r"^[^\d\-\(\.]+", "", s).replace(",", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        v = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    return -v if neg else v


def map_headers(headers, mapping, aliases):
    found, normed = {}, {norm(h): h for h in headers}
    for canon, actual in mapping.items():
        if actual in headers:
            found[canon] = actual
        elif norm(actual) in normed:
            found[canon] = normed[norm(actual)]
    for canon, names in aliases.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    return found


class Quote:
    def __init__(self, number, source):
        self.number, self.source = number, source
        self.fields, self.lines, self.notes = {}, [], []


def read_csv(path, mapping):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = map_headers(headers, mapping, ALIASES)
    quotes, order = {}, []
    if "sku" not in cols and "qty" not in cols:
        return [], headers
    for i, row in enumerate(rows, 2):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else None
        if not any((v or "").strip() for v in row.values()):
            continue
        number = get("quote_number") or "(quote)"
        if number not in quotes:
            q = Quote(number, f"{path.name} row {i}")
            for c in ALIASES:
                if c not in LINE_FIELDS:
                    q.fields[c] = get(c)
            quotes[number] = q
            order.append(number)
        q = quotes[number]
        line = {c: get(c) for c in LINE_FIELDS}
        if not any(line.values()):
            continue
        line["where"] = f"row {i}"
        q.lines.append(line)
    return [quotes[n] for n in order], headers


def quote_from_obj(obj, name, mapping):
    flat = {norm(k): v for k, v in obj.items() if not isinstance(v, (list, dict))}
    cols = map_headers(list(flat), {k: norm(v) for k, v in mapping.items()}, ALIASES)
    q = Quote(str(flat.get(cols.get("quote_number", ""), "") or name), name)
    for c in ALIASES:
        if c not in LINE_FIELDS:
            v = flat.get(cols[c]) if c in cols else None
            q.fields[c] = None if v is None else str(v)
    lines = None
    for k, v in obj.items():
        if norm(k) in ("lines", "items", "line_items") and isinstance(v, list):
            lines = v
    for j, ln in enumerate(lines or [], 1):
        lf = {norm(k): v for k, v in ln.items()}
        lcols = map_headers(list(lf), {k: norm(v) for k, v in mapping.items()}, {c: ALIASES[c] for c in LINE_FIELDS})
        line = {c: (None if lf.get(lcols[c]) is None else str(lf.get(lcols[c]))) if c in lcols else None
                for c in LINE_FIELDS}
        line["where"] = f"line {j}"
        q.lines.append(line)
    return q


def read_json(path, mapping):
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else [data]
    quotes = [quote_from_obj(o, f"{path.name}#{k}", mapping) for k, o in enumerate(items, 1) if isinstance(o, dict)]
    return quotes, []


def split_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def read_md(path, mapping):
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    q = Quote("(quote)", path.name)
    headers, i = [], 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            cand = split_row(ln)
            cols = map_headers(cand, mapping, {c: ALIASES[c] for c in LINE_FIELDS})
            if "sku" in cols and "qty" in cols and not q.lines:
                headers = cand
                j = i + 2
                while j < len(lines) and lines[j].strip().startswith("|"):
                    cells = split_row(lines[j])
                    row = dict(zip(cand, cells))
                    if any(cells):
                        line = {c: (row.get(cols[c]) or "").strip() if c in cols else None for c in LINE_FIELDS}
                        line["where"] = f"table line {j + 1}"
                        if (line["sku"] or "").lower() not in ("", "total", "subtotal"):
                            q.lines.append(line)
                    j += 1
                i = j
                continue
        m = re.match(r"^\s*[-*]?\s*\**([A-Za-z][A-Za-z .]*?)\**\s*:\s*\**(.+?)\**\s*$", ln)
        if m:
            key, val = m.group(1).strip().lower(), m.group(2).strip()
            for canon, names in MD_KEYS.items():
                if key in names and not q.fields.get(canon):
                    q.fields[canon] = val
                    break
        i += 1
    for c in ALIASES:
        q.fields.setdefault(c, None)
    if q.fields.get("quote_number"):
        q.number = q.fields["quote_number"]
    return [q], headers


def read_prices(path, mapping):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = map_headers(headers, {}, PRICE_ALIASES)
    if "sku" not in cols or "list_price" not in cols:
        return None, headers
    prices = {}
    for i, row in enumerate(rows, 2):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else ""
        sku = get("sku")
        if not sku:
            continue
        prices[sku.lower()] = {"sku": sku, "name": get("name"), "list": get("list_price"), "currency": get("currency"),
                               "floor": get("floor_price"), "max": get("max_discount_percent"), "row": i}
    return prices, headers


def parse_date(text):
    if not text:
        return None
    s = str(text).strip()
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(text)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("quote", type=pathlib.Path, help="a .csv, .json or .md quote or proposal")
    ap.add_argument("--price-list", type=pathlib.Path, help="price list CSV (sku, list_price, currency, ...)")
    ap.add_argument("--max-discount", help="discount limit in percent for SKUs whose price list row has none")
    ap.add_argument("--approved-discount", help="discounts up to this percent are accepted as signed off")
    ap.add_argument("--currency", help="the currency to expect when the price list mixes currencies")
    ap.add_argument("--as-of", help="date for the expiry check, YYYY-MM-DD (default: today)")
    ap.add_argument("--decimals", type=int, default=2)
    ap.add_argument("--tolerance", default="0.01", help="largest rounding difference accepted and listed (default 0.01)")
    ap.add_argument("--map", action="append", default=[], help="canonical=header for a column the script missed")
    args = ap.parse_args()

    src = args.quote
    if not src.exists():
        print(f"blocked: {src} does not exist")
        return 2
    if src.suffix.lower() in (".xlsx", ".xls", ".numbers", ".pdf", ".docx"):
        print(f"blocked: {src.name} is not read; export the quote to CSV, JSON or Markdown first")
        return 2
    if not args.price_list:
        print("blocked: no price list; pass --price-list prices.csv (sku, list_price, currency)")
        return 2
    if not args.price_list.exists():
        print(f"blocked: price list {args.price_list} does not exist")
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
    try:
        asof = parse_date(args.as_of) if args.as_of else datetime.date.today()
        tol = Decimal(args.tolerance)
        max_default = amount(args.max_discount)
        approved = amount(args.approved_discount)
    except (ValueError, InvalidOperation) as exc:
        print(f"blocked: bad option value {exc}")
        return 2
    step = Decimal(1).scaleb(-args.decimals)
    rq = lambda d: d.quantize(step, ROUND_HALF_UP)

    prices, pheaders = read_prices(args.price_list, mapping)
    if prices is None:
        print(f"price list columns seen: {', '.join(pheaders) or '(none)'}")
        print("blocked: the price list needs sku and list_price columns")
        return 2
    try:
        if src.suffix.lower() == ".json":
            quotes, headers = read_json(src, mapping)
        elif src.suffix.lower() in (".md", ".markdown", ".txt"):
            quotes, headers = read_md(src, mapping)
        else:
            quotes, headers = read_csv(src, mapping)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    quotes = [q for q in quotes if q.lines]
    if not quotes:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no quote lines found in {src}; name the columns with --map sku=<header> --map qty=<header>")
        return 2
    list_ccys = {p["currency"].upper() for p in prices.values() if p["currency"]}

    print(f"proposal check: {len(quotes)} quote(s) from {src}; price list {args.price_list.name} ({len(prices)} SKUs)")
    print(f"as of {asof}; rounding {args.decimals} decimals, tolerance {tol}"
          + (f"; approved discount up to {approved}%" if approved is not None else ""))
    fails, unverified, warns, infos = [], [], [], []

    for q in quotes:
        tag = q.number
        f = q.fields
        for n in q.notes:
            warns.append(f"{tag}: {n}")
        # currency
        qccy = (f.get("currency") or args.currency or "").upper()
        if not qccy:
            if len(list_ccys) > 1:
                print(f"blocked: {tag} has no currency and the price list mixes {', '.join(sorted(list_ccys))}; "
                      "pass --currency")
                return 2
            qccy = next(iter(list_ccys), "")
        # lines
        subtotal_calc, line_ok = Decimal(0), True
        for ln in q.lines:
            where = f"{tag} {ln['where']}"
            sku = (ln.get("sku") or "").strip()
            try:
                qty = amount(ln.get("qty"))
                price = amount(ln.get("unit_price"))
                disc = amount(ln.get("discount_percent")) or Decimal(0)
                stated = amount(ln.get("line_total"))
            except ValueError as exc:
                unverified.append(f"{where}: cannot read the value {exc}")
                line_ok = False
                continue
            p = prices.get(sku.lower())
            if not sku:
                unverified.append(f"{where}: no SKU")
            elif p is None:
                fails.append(f"{where}: SKU {sku} is not on the price list")
            if qty is None or price is None:
                unverified.append(f"{where}: quantity or unit price missing")
                line_ok = False
                if stated is not None:
                    subtotal_calc += stated
                continue
            effective = price * (1 - disc / 100)
            expected = rq(qty * effective)
            if stated is None:
                infos.append(f"{where}: no line total stated; {expected} used")
                stated = expected
            else:
                diff = abs(stated - expected)
                if diff > tol:
                    fails.append(f"{where}: line total says {stated}, expected {expected} "
                                 f"({qty} x {price}" + (f" less {disc}%" if disc else "") + f"), off by {rq(diff)}")
                elif diff > 0:
                    infos.append(f"{where}: rounding difference of {diff} on the line total")
            subtotal_calc += stated
            if p is None:
                continue
            if p["currency"] and qccy and p["currency"].upper() != qccy:
                fails.append(f"{where}: quote is in {qccy} but {sku} is listed in {p['currency'].upper()}")
                continue
            try:
                lst = amount(p["list"])
                floor = amount(p["floor"])
                pmax = amount(p["max"])
            except ValueError as exc:
                unverified.append(f"{where}: price list row {p['row']} has an unreadable value {exc}")
                continue
            if lst is None or lst == 0:
                unverified.append(f"{where}: price list has no list price for {sku}")
                continue
            if effective > lst:
                warns.append(f"{where}: {sku} quoted at {rq(effective)}, above its list price {lst}")
                continue
            off = (1 - effective / lst) * 100
            off_r = off.quantize(Decimal("0.01"), ROUND_HALF_UP)
            if price != lst and disc == 0 and effective < lst:
                infos.append(f"{where}: unit price {price} is below list {lst} ({off_r}% off)")
            if off <= Decimal("0.005"):
                continue
            limit = pmax if pmax is not None else max_default
            if floor is not None and effective < floor:
                if approved is not None and off <= approved:
                    infos.append(f"{where}: {sku} at {rq(effective)} is below its floor {floor} "
                                 f"({off_r}% off); accepted as approved up to {approved}%")
                else:
                    fails.append(f"{where}: {sku} at {rq(effective)} is below its floor price {floor} ({off_r}% off list)")
                continue
            if limit is not None and off > limit + Decimal("0.005"):
                if approved is not None and off <= approved + Decimal("0.005"):
                    infos.append(f"{where}: {sku} discount {off_r}% is over the {limit}% limit; "
                                 f"accepted as approved up to {approved}%")
                else:
                    fails.append(f"{where}: {sku} discount {off_r}% is over the {limit}% limit")
                continue
            if limit is None and floor is None:
                if approved is not None and off <= approved + Decimal("0.005"):
                    infos.append(f"{where}: {sku} discount {off_r}% accepted as approved up to {approved}%")
                else:
                    unverified.append(f"{where}: {sku} discount {off_r}% has no known limit "
                                      "(no max or floor on the price list; use --max-discount or --approved-discount)")
                continue
            infos.append(f"{where}: {sku} discount {off_r}% within its limit")
        # totals
        try:
            sub = amount(f.get("subtotal"))
            qdisc = amount(f.get("discount_total")) or Decimal(0)
            rate = amount(f.get("tax_rate"))
            tax = amount(f.get("tax_total"))
            total = amount(f.get("total"))
        except ValueError as exc:
            unverified.append(f"{tag}: cannot read the quote value {exc}")
            sub = total = tax = rate = None
            qdisc = Decimal(0)
        if line_ok:
            if sub is not None and abs(sub - subtotal_calc) > tol:
                fails.append(f"{tag}: subtotal says {sub}, the lines add up to {rq(subtotal_calc)}")
            base = (sub if sub is not None else subtotal_calc) - qdisc
            if rate is not None:
                tax_exp = rq(base * rate / 100)
                if tax is not None and abs(tax - tax_exp) > tol:
                    fails.append(f"{tag}: tax says {tax}, expected {tax_exp} ({rate}% of {rq(base)})")
                elif tax is None:
                    tax = tax_exp
            elif tax is not None and tax != 0:
                unverified.append(f"{tag}: tax {tax} is stated with no tax rate; the tax is not verified")
            if total is None:
                unverified.append(f"{tag}: no total stated")
            else:
                exp_total = rq(base + (tax or Decimal(0)))
                if abs(total - exp_total) > tol:
                    fails.append(f"{tag}: total says {total}, expected {exp_total}")
        # dates and terms
        try:
            issue = parse_date(f.get("issue_date"))
            until = parse_date(f.get("valid_until"))
        except ValueError as exc:
            unverified.append(f"{tag}: cannot read the date {exc}")
            issue = until = None
            f["valid_until"] = f.get("valid_until") or "unreadable"
        if not f.get("valid_until"):
            fails.append(f"{tag}: no expiry (valid-until) date")
        elif until is not None:
            if issue is not None and until <= issue:
                fails.append(f"{tag}: valid until {until} is not after the issue date {issue}")
            elif until < asof:
                fails.append(f"{tag}: expired on {until} (as of {asof})")
            else:
                infos.append(f"{tag}: valid until {until}")
        if not (f.get("payment_terms") or "").strip():
            fails.append(f"{tag}: no payment terms")
        if not issue and f.get("issue_date") is None:
            warns.append(f"{tag}: no issue date")
        print(f"checked {tag}: {len(q.lines)} line(s), currency {qccy or 'not stated'}")

    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in infos:
        print(f"info {x}")
    print("This checks arithmetic against the price list given. It is not legal advice and does not review contract terms.")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s) in {len(quotes)} quote(s)")
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked")
        return 2
    print(f"RESULT pass: {len(quotes)} quote(s) match the price list, maths, expiry and terms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
