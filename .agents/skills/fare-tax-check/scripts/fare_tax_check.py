#!/usr/bin/env python3
"""Check booking price maths from a CSV: fare + taxes + fees per passenger and per booking, the currency
conversion at the stated rate, and refunds against what was paid. Read-only.

  fare_tax_check.py bookings.csv
  fare_tax_check.py bookings.csv --decimals 2 --tolerance 0.01 --fx-tolerance 0.01
  fare_tax_check.py bookings.csv --map booking="Locator" --map passenger_total="Ticket amount"
  fare_tax_check.py bookings.csv --component "Airport charge"

Input: one row per passenger per booking. Booking-level columns (booking total, rate, charged amount, paid)
may be repeated on every row of the booking or given on one row only.

What it checks:
  passenger   base fare + every tax column + every fee column - discount = the passenger total
  breakdown   the tax columns add up to a stated taxes total, the fee columns to a stated fees total
  booking     the passenger totals add up to the booking total; one currency per booking; booking-level
              values agree on every row that gives them
  conversion  booking total x fx_rate = the charged amount, rounded to the charged currency
              (fx_rate = units of the charged currency for one unit of the fare currency); a mismatch that
              fits the rate applied the other way is named
  refunds     a passenger's refund is not more than that passenger's total (when the refund is in the fare
              currency); the booking's refunds together are not more than what was paid: the paid column,
              else the charged amount, else the booking total, whichever is in the refund's currency.
              paid is read in the charged currency (the fare currency when none is given); refunds in
              refund_currency, else the charged currency, else the fare currency. Negative refunds are
              read by their size.

Tax and fee columns are found by name: headers starting tax_, fee_, surcharge_ or charge_ (after lower-casing
and turning spaces into _), plus any header named with --component. Empty cells count as zero.
Rounding: each currency's decimals come from references/currency-decimals.json (an example set; unknown
currencies use 2 with a warning) unless --decimals is given. The default tolerance is one unit of the last
decimal; differences inside it are listed as rounding, not failures.

It checks arithmetic against the amounts written in the file. It does not know whether a tax or fee is the
right one for a route or a country. Not tax, legal or financial advice.

Canonical names for --map: booking passenger currency base_fare tax_total fee_total discount passenger_total
booking_total fx_rate charged_currency charged_amount paid refund refund_currency.

Exit codes: 0 = pass, 1 = fail (a total, breakdown, conversion or refund that does not add up, mixed
            currencies, rows that disagree), 2 = not verified (an amount the maths needs is missing or
            unreadable, a conversion with no rate) or blocked (no file, no rows, columns it cannot map).
            The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
DECIMALS_FILE = HERE.parent / "references" / "currency-decimals.json"

ALIASES = {
    "booking": ["booking_ref", "booking", "booking_id", "booking_reference", "pnr", "record_locator", "locator",
                "confirmation", "order_id"],
    "passenger": ["passenger", "passenger_name", "pax", "pax_name", "traveller", "traveler", "guest", "name"],
    "currency": ["currency", "fare_currency", "ccy", "curr"],
    "base_fare": ["base_fare", "base", "fare", "base_amount", "net_fare", "room_rate"],
    "tax_total": ["taxes", "tax_total", "total_tax", "total_taxes", "taxes_total"],
    "fee_total": ["fees", "fee_total", "total_fees", "fees_total"],
    "discount": ["discount", "discount_total"],
    "passenger_total": ["passenger_total", "pax_total", "ticket_total", "total_per_passenger", "total"],
    "booking_total": ["booking_total", "total_booking", "order_total", "grand_total", "booking_amount"],
    "fx_rate": ["fx_rate", "exchange_rate", "conversion_rate", "rate"],
    "charged_currency": ["charged_currency", "card_currency", "payment_currency", "billing_currency"],
    "charged_amount": ["charged_amount", "amount_charged", "charged", "card_amount", "payment_amount"],
    "paid": ["paid", "amount_paid", "paid_amount"],
    "refund": ["refund", "refund_amount", "refunded", "amount_refunded"],
    "refund_currency": ["refund_currency"],
}
BOOKING_LEVEL = ["booking_total", "fx_rate", "charged_currency", "charged_amount", "paid", "refund_currency"]
TAX_PREFIXES = ("tax_",)
FEE_PREFIXES = ("fee_", "surcharge_", "charge_")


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
    if not value.is_finite():
        raise ValueError(text)
    return -value if neg else value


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


def load_decimals():
    try:
        data = json.loads(DECIMALS_FILE.read_text(encoding="utf-8"))
        table = {k.upper(): int(v["value"]) for k, v in data["currencies"].items()}
        return table, int(data["default"]["value"]), True
    except (OSError, ValueError, KeyError, TypeError):
        return {}, 2, False


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="a CSV with one row per passenger per booking")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--component", action="append", default=[], metavar="HEADER",
                   help="count this column as a fee component (repeatable); prefix with tax: for a tax, e.g. tax:YQ")
    p.add_argument("--decimals", type=int, help="round every currency to this many decimals (default: per currency)")
    p.add_argument("--tolerance", help="largest difference accepted as rounding on fare sums (default one minor unit)")
    p.add_argument("--fx-tolerance", help="largest difference accepted on a conversion (default one minor unit "
                   "of the charged currency)")
    args = p.parse_args()

    src = pathlib.Path(args.source)
    if not src.exists():
        print(f"blocked: {src} does not exist")
        return 2
    if src.is_dir():
        print(f"blocked: {src} is a folder; give one CSV file (export the bookings to CSV first)")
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
        tol_arg = Decimal(args.tolerance) if args.tolerance else None
        fxtol_arg = Decimal(args.fx_tolerance) if args.fx_tolerance else None
    except InvalidOperation:
        print("blocked: --tolerance and --fx-tolerance take a number, e.g. 0.01")
        return 2

    try:
        with open(src, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2

    cols = map_headers(headers, mapping)
    used = set(cols.values())
    taxes, fees = [], []
    for spec in args.component:
        kind, _, name = spec.partition(":") if spec.lower().startswith(("tax:", "fee:")) else ("fee", "", spec)
        hit = name if name in headers else {norm(h): h for h in headers}.get(norm(name))
        if not hit:
            print(f"columns seen: {', '.join(headers) or '(none)'}")
            print(f"blocked: --component {spec!r} is not a column in {src.name}")
            return 2
        (taxes if kind.lower() == "tax" else fees).append(hit)
        used.add(hit)
    for h in headers:
        n = norm(h)
        if h in used:
            continue
        if n.startswith(TAX_PREFIXES):
            taxes.append(h)
        elif n.startswith(FEE_PREFIXES):
            fees.append(h)

    if "booking" not in cols:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print("blocked: no booking reference column found; name it with --map booking=<header>")
        return 2
    if "base_fare" not in cols:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print("blocked: no base fare column found; name it with --map base_fare=<header>")
        return 2
    data_rows = [(i, r) for i, r in enumerate(rows, 2) if (r.get(cols["booking"]) or "").strip()]
    if not data_rows:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no booking rows found in {src}")
        return 2

    dec_table, dec_default, dec_ok = load_decimals()
    warns, unknown_ccy = [], set()

    def decimals(ccy):
        if args.decimals is not None:
            return args.decimals
        c = (ccy or "").upper()
        if c in dec_table:
            return dec_table[c]
        if c not in unknown_ccy:
            unknown_ccy.add(c)
            warns.append(f"currency {c or '(none given)'} is not in references/currency-decimals.json; "
                         f"rounded to {dec_default} decimals (set --decimals if that is wrong)")
        return dec_default

    def unit(ccy):
        return Decimal(1).scaleb(-decimals(ccy))

    def q(d, ccy):
        return d.quantize(unit(ccy), rounding=ROUND_HALF_UP)

    get = lambda row, c: (row.get(cols[c]) or "").strip() if c in cols else ""

    bookings, order = {}, []
    for i, row in data_rows:
        ref = get(row, "booking")
        if ref not in bookings:
            bookings[ref] = {"rows": [], "fields": {}, "disagree": [], "currencies": set()}
            order.append(ref)
        b = bookings[ref]
        b["rows"].append((i, row))
        ccy = get(row, "currency").upper()
        if ccy:
            b["currencies"].add(ccy)
        for c in BOOKING_LEVEL:
            v = get(row, c)
            if not v:
                continue
            prev = b["fields"].get(c)
            if prev is None:
                b["fields"][c] = v
            elif prev != v:
                if c.endswith("currency"):
                    same = prev.upper() == v.upper()
                else:
                    try:
                        same = money(prev) == money(v)
                    except ValueError:
                        same = False
                if not same:
                    b["disagree"].append(f"rows disagree on {c} ({prev} vs {v} at row {i}); the first was used")

    print(f"fare check: {len(data_rows)} passenger rows in {len(bookings)} bookings from {src}")
    print(f"tax columns: {', '.join(taxes) or '(none)'}; fee columns: {', '.join(fees) or '(none)'}"
          + (f"; taxes total: {cols['tax_total']}" if "tax_total" in cols else "")
          + (f"; fees total: {cols['fee_total']}" if "fee_total" in cols else ""))
    print("rounding: " + (f"{args.decimals} decimals for every currency" if args.decimals is not None
                          else "per currency from references/currency-decimals.json (unverified example set)")
          + (f"; tolerance {tol_arg}" if tol_arg is not None else "; tolerance one minor unit"))
    if not dec_ok:
        warns.append("references/currency-decimals.json could not be read; every currency rounded to 2 decimals")

    fails, unverified, info = [], [], []
    clean = 0
    for ref in order:
        b = bookings[ref]
        bad, nv = [], []
        bad.extend(b["disagree"])
        if len(b["currencies"]) > 1:
            bad.append(f"more than one fare currency: {', '.join(sorted(b['currencies']))}")
        ccy = sorted(b["currencies"])[0] if b["currencies"] else ""
        tol = tol_arg if tol_arg is not None else unit(ccy)
        seen_pax = {}
        pax_sum, any_stated, pax_ok = Decimal(0), False, True
        refunds = []
        for i, row in b["rows"]:
            pax = get(row, "passenger") or f"row {i}"
            where = f"{pax} (row {i})"
            if pax in seen_pax and get(row, "passenger"):
                warns.append(f"{ref}: {pax} appears on rows {seen_pax[pax]} and {i}; each row is checked as its own fare")
            seen_pax.setdefault(pax, i)
            try:
                base = money(get(row, "base_fare"))
                tparts = [(h, money(row.get(h))) for h in taxes]
                fparts = [(h, money(row.get(h))) for h in fees]
                t_stated, f_stated = money(get(row, "tax_total")), money(get(row, "fee_total"))
                disc = money(get(row, "discount")) or Decimal(0)
                stated = money(get(row, "passenger_total"))
            except ValueError as exc:
                nv.append(f"{where}: unreadable amount {exc}")
                pax_ok = False
                continue
            try:
                refund = money(get(row, "refund"))
            except ValueError as exc:
                nv.append(f"{where}: unreadable refund {exc}")
                refund = None
            t_sum = sum((v for _, v in tparts if v is not None), Decimal(0))
            f_sum = sum((v for _, v in fparts if v is not None), Decimal(0))
            t_has = any(v is not None for _, v in tparts)
            f_has = any(v is not None for _, v in fparts)
            if t_has and t_stated is not None and abs(t_stated - t_sum) > tol:
                bad.append(f"{where}: tax columns add up to {q(t_sum, ccy)}, but the taxes total says {t_stated}")
            if f_has and f_stated is not None and abs(f_stated - f_sum) > tol:
                bad.append(f"{where}: fee columns add up to {q(f_sum, ccy)}, but the fees total says {f_stated}")
            t_use = t_sum if t_has else (t_stated or Decimal(0))
            f_use = f_sum if f_has else (f_stated or Decimal(0))
            computed = None
            if base is None:
                if stated is None:
                    nv.append(f"{where}: no base fare and no passenger total")
                    pax_ok = False
                    continue
                nv.append(f"{where}: no base fare, so the passenger total {stated} is not checked")
            else:
                computed = q(base + t_use + f_use - disc, ccy)
                if stated is not None:
                    diff = abs(stated - computed)
                    parts = f"base {q(base, ccy)} + taxes {q(t_use, ccy)} + fees {q(f_use, ccy)}" + \
                        (f" - discount {q(disc, ccy)}" if disc else "")
                    if diff > tol:
                        bad.append(f"{where}: {parts} = {computed}, but the passenger total says {stated} "
                                   f"(off by {q(diff, ccy)})")
                    elif diff:
                        info.append(f"{ref} {where}: total {stated} vs {computed}, a rounding difference within {tol}")
            if stated is not None:
                any_stated = True
            amount = stated if stated is not None else computed
            pax_sum += amount
            if refund is not None:
                if refund < 0:
                    info.append(f"{ref} {where}: refund written as negative ({refund}); its size is checked")
                    refund = -refund
                refunds.append((where, refund, amount))

        # booking total
        try:
            bt = money(b["fields"].get("booking_total"))
        except ValueError as exc:
            nv.append(f"unreadable booking total {exc}")
            bt = None
        if bt is not None and pax_ok:
            diff = abs(bt - pax_sum)
            if diff > tol:
                bad.append(f"booking total says {bt}, the {len(b['rows'])} passenger total(s) add up to "
                           f"{q(pax_sum, ccy)} (off by {q(diff, ccy)})")
            elif diff:
                info.append(f"{ref}: booking total {bt} vs {q(pax_sum, ccy)}, a rounding difference within {tol}")
        elif bt is None and not any_stated:
            nv.append("no passenger total and no booking total to check the fare sums against")
        booking_amount = bt if bt is not None else (q(pax_sum, ccy) if pax_ok else None)

        # conversion
        f = b["fields"]
        cc = (f.get("charged_currency") or ccy).upper()
        try:
            rate = money(f.get("fx_rate"))
            charged = money(f.get("charged_amount"))
        except ValueError as exc:
            nv.append(f"unreadable conversion value {exc}")
            rate = charged = None
            f = {}
        if charged is not None:
            fxtol = fxtol_arg if fxtol_arg is not None else unit(cc)
            if booking_amount is None:
                nv.append("conversion not checked: the booking amount could not be worked out")
            elif rate is None and cc and ccy and cc != ccy:
                nv.append(f"charged {charged} {cc} for a {ccy} fare, but no fx_rate is given; conversion not checked")
            elif rate is not None and rate <= 0:
                bad.append(f"fx_rate {rate} is not a positive number")
            else:
                r = rate if rate is not None else Decimal(1)
                expect = q(booking_amount * r, cc)
                diff = abs(charged - expect)
                if diff > fxtol:
                    msg = (f"{booking_amount} {ccy or '?'} x {r} = {expect} {cc}, but the charged amount says "
                           f"{charged} (off by {q(diff, cc)})")
                    if rate is not None and abs(charged - q(booking_amount / r, cc)) <= fxtol:
                        msg += "; it matches the rate applied the other way (divided instead of multiplied)"
                    bad.append(msg)
                elif diff:
                    info.append(f"{ref}: charged {charged} vs {expect} {cc}, a rounding difference within {fxtol}")
        elif rate is not None:
            warns.append(f"{ref}: fx_rate {rate} given but no charged amount, so the conversion is not checked")

        # refunds
        if refunds:
            rc = (f.get("refund_currency") or cc or ccy).upper()
            for where, refund, amount in refunds:
                if amount is not None and (not rc or rc == ccy) and refund - amount > tol:
                    bad.append(f"{where}: refund {refund} is more than the {amount} this passenger paid "
                               f"(over by {q(refund - amount, ccy)})")
            total_ref = sum(r for _, r, _ in refunds)
            try:
                paid = money(f.get("paid"))
            except ValueError as exc:
                nv.append(f"unreadable paid amount {exc}")
                paid = None
            limit, label = None, ""
            if paid is not None and rc == cc:
                limit, label = paid, "paid"
            elif charged is not None and rc == cc:
                limit, label = charged, "the charged amount"
            elif rc == ccy and booking_amount is not None:
                limit, label = booking_amount, "the booking total"
            if limit is None:
                nv.append(f"refunds of {total_ref} {rc} not checked: no paid amount in {rc}")
            elif total_ref - limit > unit(rc):
                bad.append(f"refunds add up to {total_ref} {rc}, more than {label} {limit} "
                           f"(over by {q(total_ref - limit, rc)})")
            else:
                info.append(f"{ref}: refunds {total_ref} {rc} within {label} {limit}")

        for x in bad:
            fails.append(f"{ref}: {x}")
        for x in nv:
            unverified.append(f"{ref}: {x}")
        if not bad and not nv:
            clean += 1

    print(f"checked and fine: {clean} of {len(bookings)} bookings")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: arithmetic on the amounts in the file only; whether a tax or fee is the right one is not checked")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those bookings are not a pass")
        return 2
    print(f"RESULT pass: {len(bookings)} bookings, fares, taxes, fees, conversions and refunds add up")
    return 0


if __name__ == "__main__":
    sys.exit(main())
