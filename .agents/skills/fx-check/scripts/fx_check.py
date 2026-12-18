#!/usr/bin/env python3
"""Check currency conversions against a rates file: the rate for the stated date, the converted amount after
the declared rounding, and rates that are missing or stale. Read-only.

  fx_check.py conversions.csv --rates rates.csv
  fx_check.py conversions.csv --rates rates.json --max-age 3 --rounding half-even
  fx_check.py conversions.csv --rates rates.csv --decimals 2 --map amount="Amt (src)" --map converted="Amt (USD)"

Conversions file (CSV), one row per conversion. Columns are found by common names:
  id         id, ref, reference, txn_id, transaction_id         (optional; the row number is used if absent)
  date       date, value_date, rate_date, trade_date, posting_date
  from       from, from_currency, source_currency, ccy_from, currency
  to         to, to_currency, target_currency, ccy_to, functional_currency
  amount     amount, source_amount, from_amount, original_amount
  rate       rate, fx_rate, stated_rate, exchange_rate          (optional; checked when present)
  converted  converted, converted_amount, to_amount, target_amount, amount_converted
--map canonical=header (repeatable) names a column the script missed.

Rates file: CSV with columns date, from (or base), to (or quote), rate; or JSON, a list of objects with the
same keys, or {"rates": [...]}. One rate means: 1 unit of `from` = rate units of `to`.

What it checks, per conversion:
  rate found     a rate for the pair dated on the conversion date; with --max-age N an earlier rate up to N
                 days old is used and shown as a WARN. Older than that is STALE; none on or before the date
                 is MISSING. Both are listed as not verified. With --allow-inverse a rate for to/from is used
                 as 1/rate.
  stated rate    the rate on the row equals the file's rate (to the decimals the row states, for an inverse)
  converted      amount x the file's rate, rounded to the currency's decimals with --rounding, equals the
                 converted amount on the row (within --tolerance, default 0)
And in the rates file: two different rates for the same pair and date fail.

Decimals per currency come from references/currency-decimals.json (an example set, unverified) unless
--decimals is given. Rounding: half-up (default), half-even, half-down, down, up.

It checks arithmetic against the user's own rates. It does not judge which rate a standard requires
(IAS 21, ASC 830 or a tax rule). Not accounting or tax advice.

Exit codes: 0 = pass, 1 = fail (a stated rate or converted amount that does not match, conflicting rates),
            2 = not verified (a missing or stale rate, an unreadable value, a currency with no decimals)
                or blocked (no file, no rows, columns it cannot map). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys
from decimal import (Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP,
                     ROUND_UP)

HERE = pathlib.Path(__file__).resolve().parent
DECIMALS_FILE = HERE.parent / "references" / "currency-decimals.json"
MODES = {"half-up": ROUND_HALF_UP, "half-even": ROUND_HALF_EVEN, "half-down": ROUND_HALF_DOWN,
         "down": ROUND_DOWN, "up": ROUND_UP}
ALIASES = {
    "id": ["id", "ref", "reference", "txn_id", "transaction_id", "conversion_id"],
    "date": ["date", "value_date", "rate_date", "trade_date", "posting_date", "conversion_date"],
    "from": ["from", "from_currency", "source_currency", "ccy_from", "currency", "from_ccy"],
    "to": ["to", "to_currency", "target_currency", "ccy_to", "functional_currency", "to_ccy"],
    "amount": ["amount", "source_amount", "from_amount", "original_amount"],
    "rate": ["rate", "fx_rate", "stated_rate", "exchange_rate"],
    "converted": ["converted", "converted_amount", "to_amount", "target_amount", "amount_converted"],
}
REQUIRED = ["date", "from", "to", "amount", "converted"]
RATE_ALIASES = {"date": ["date", "rate_date", "as_of"], "from": ["from", "base", "from_currency", "source"],
                "to": ["to", "quote", "to_currency", "target"], "rate": ["rate", "fx_rate", "value"]}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def num(text):
    """Parse a number; None if empty, ValueError if unreadable."""
    if text is None or str(text).strip() == "":
        return None
    s = str(text).strip().replace(",", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    if not value.is_finite():
        raise ValueError(text)
    return -value if neg else value


def day(text):
    if text is None or str(text).strip() == "":
        raise ValueError("(empty)")
    try:
        return datetime.date.fromisoformat(str(text).strip()[:10])
    except ValueError:
        raise ValueError(text)


def find_columns(headers, aliases, mapping):
    normed = {norm(h): h for h in headers}
    found = {}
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


def load_rates(path):
    """Return (table {(from,to): {date: rate}}, conflicts, unreadable)."""
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        rows = data.get("rates", []) if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ValueError("JSON rates file is not a list of {date, from, to, rate}")
        rows = [r for r in rows if isinstance(r, dict)]
        headers = sorted({k for r in rows for k in r})
    else:
        reader = csv.DictReader(text.splitlines())
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = find_columns(headers, RATE_ALIASES, {})
    missing = [c for c in RATE_ALIASES if c not in cols]
    if missing:
        raise KeyError(f"rates file has no {', '.join(missing)} column; columns seen: {', '.join(headers) or '(none)'}")
    table, conflicts, unreadable = {}, [], []
    for i, r in enumerate(rows, start=2):
        try:
            d = day(r.get(cols["date"]))
            rate = num(r.get(cols["rate"]))
            if rate is None or rate <= 0:
                raise ValueError(r.get(cols["rate"]))
        except ValueError as exc:
            unreadable.append(f"rates row {i}: unreadable date or rate {exc}")
            continue
        pair = (str(r.get(cols["from"], "")).strip().upper(), str(r.get(cols["to"], "")).strip().upper())
        seen = table.setdefault(pair, {})
        if d in seen and seen[d] != rate:
            conflicts.append(f"rates file has two rates for {pair[0]}/{pair[1]} on {d}: {seen[d]} and {rate}")
        seen.setdefault(d, rate)
    return table, conflicts, unreadable


def lookup(table, frm, to, on, max_age, allow_inverse):
    """Return (rate, rate_date, how) or (None, latest_earlier_date or None, 'missing'|'stale')."""
    choices = [((frm, to), False)] + ([((to, frm), True)] if allow_inverse else [])
    best_stale = None
    for pair, inverse in choices:
        dates = table.get(pair, {})
        earlier = [d for d in dates if d <= on]
        if not earlier:
            continue
        d = max(earlier)
        if (on - d).days > max_age:
            best_stale = max(best_stale, d) if best_stale else d
            continue
        rate = dates[d]
        return (Decimal(1) / rate if inverse else rate), d, ("inverse" if inverse else "direct")
    return None, best_stale, ("stale" if best_stale else "missing")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("conversions", type=pathlib.Path, help="CSV of conversions, one per row")
    ap.add_argument("--rates", type=pathlib.Path, help="the user's rates file (CSV or JSON)")
    ap.add_argument("--max-age", type=int, default=0, help="days an earlier rate may be carried forward (default 0)")
    ap.add_argument("--rounding", choices=sorted(MODES), default="half-up", help="declared rounding (default half-up)")
    ap.add_argument("--decimals", type=int, help="decimals for every converted amount (else per currency)")
    ap.add_argument("--tolerance", default="0", help="allowed difference on a converted amount (default 0)")
    ap.add_argument("--allow-inverse", action="store_true", help="use 1/rate from a to/from rate when from/to is absent")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    args = ap.parse_args()

    if not args.conversions.exists():
        print(f"conversions file {args.conversions} does not exist")
        print("blocked: give the path to a CSV of conversions")
        return 2
    if args.rates is None:
        print("no --rates file given; the conversions cannot be checked against stated rates")
        print("blocked: give the rates file with --rates (date, from, to, rate)")
        return 2
    if not args.rates.exists():
        print(f"rates file {args.rates} does not exist")
        print("blocked: give the path to the rates file")
        return 2
    mapping = {}
    for m in args.map:
        canon, _, header = m.partition("=")
        if canon not in ALIASES or not header:
            print(f"--map {m}: '{canon}' is not a canonical name ({', '.join(ALIASES)})")
            print("blocked: fix the --map argument")
            return 2
        mapping[canon] = header
    try:
        tolerance = Decimal(args.tolerance)
    except InvalidOperation:
        print(f"--tolerance {args.tolerance} is not a number")
        print("blocked: fix --tolerance")
        return 2
    if args.max_age < 0 or (args.decimals is not None and args.decimals < 0):
        print("--max-age and --decimals cannot be negative")
        print("blocked: fix the arguments")
        return 2

    try:
        table, conflicts, rate_unreadable = load_rates(args.rates)
    except (KeyError, ValueError, json.JSONDecodeError) as exc:
        print(f"rates file {args.rates}: {exc.args[0] if exc.args else exc}")
        print("blocked: the rates file needs date, from, to and rate")
        return 2
    if not table:
        print(f"rates file {args.rates} has no readable rates")
        print("blocked: the rates file is empty")
        return 2
    decimals = {}
    if args.decimals is None and DECIMALS_FILE.exists():
        data = json.loads(DECIMALS_FILE.read_text(encoding="utf-8"))
        decimals = {k: int(v["value"]) for k, v in data.get("decimals", {}).items()}

    with open(args.conversions, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = find_columns(headers, ALIASES, mapping)
    missing = [c for c in REQUIRED if c not in cols]
    if missing:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"no column for: {', '.join(missing)}; name them with --map, e.g. --map {missing[0]}=\"<header>\"")
        print("blocked: columns the script cannot map")
        return 2
    if not rows:
        print(f"{args.conversions} has a header but no conversions")
        print("blocked: no conversions to check")
        return 2

    mode = MODES[args.rounding]
    print(f"checked: {len(rows)} conversions in {args.conversions} against {sum(len(v) for v in table.values())} "
          f"rates in {args.rates}")
    print(f"rules: rate dated on the conversion date (carry forward up to {args.max_age} days), "
          f"rounding {args.rounding}, decimals {args.decimals if args.decimals is not None else 'per currency'}, "
          f"tolerance {tolerance}" + (", inverse rates allowed" if args.allow_inverse else ""))
    if args.decimals is None:
        print("note: decimals per currency come from references/currency-decimals.json, an unverified example set")
    fails = list(conflicts)
    unverified = list(rate_unreadable)
    warns, clean = [], 0
    for i, r in enumerate(rows, start=2):
        ref = (r.get(cols["id"]) or "").strip() if "id" in cols else ""
        tag = ref or f"row {i}"
        frm = (r.get(cols["from"]) or "").strip().upper()
        to = (r.get(cols["to"]) or "").strip().upper()
        try:
            on = day(r.get(cols["date"]))
        except ValueError as exc:
            unverified.append(f"{tag}: unreadable date {exc}")
            continue
        try:
            amount = num(r.get(cols["amount"]))
            stated_conv = num(r.get(cols["converted"]))
            stated_rate = num(r.get(cols["rate"])) if "rate" in cols else None
        except ValueError as exc:
            unverified.append(f"{tag}: unreadable number {exc}")
            continue
        if amount is None or stated_conv is None:
            unverified.append(f"{tag}: amount or converted amount is empty")
            continue
        if not frm or not to:
            unverified.append(f"{tag}: currency is empty")
            continue
        places = args.decimals if args.decimals is not None else decimals.get(to)
        if places is None:
            unverified.append(f"{tag}: no decimals known for {to}; give --decimals or add it to the decimals file")
            continue
        if frm == to:
            rate, rdate, how = Decimal(1), on, "same"
        else:
            rate, rdate, how = lookup(table, frm, to, on, args.max_age, args.allow_inverse)
        if how == "missing":
            unverified.append(f"{tag}: MISSING rate for {frm}/{to} on or before {on}")
            continue
        if how == "stale":
            unverified.append(f"{tag}: STALE rate for {frm}/{to}: newest is {rdate}, {(on - rdate).days} days before "
                              f"{on} (limit {args.max_age})")
            continue
        bad = []
        if rdate != on:
            warns.append(f"{tag}: {frm}/{to} rate from {rdate} carried forward to {on} ({(on - rdate).days} days)")
        if how == "inverse":
            warns.append(f"{tag}: {frm}/{to} worked out as 1 / the {to}/{frm} rate")
        if stated_rate is not None:
            expect_rate = rate
            if how == "inverse" and stated_rate.as_tuple().exponent < 0:
                expect_rate = rate.quantize(Decimal(1).scaleb(stated_rate.as_tuple().exponent), ROUND_HALF_UP)
            if stated_rate != expect_rate:
                bad.append(f"stated rate {stated_rate} but the rates file gives {expect_rate} for {frm}/{to} on {rdate}")
        expect = (amount * rate).quantize(Decimal(1).scaleb(-places), mode)
        if abs(stated_conv - expect) > tolerance:
            bad.append(f"converted {stated_conv} {to}, but {amount} {frm} x {rate.normalize() if how != 'inverse' else rate} "
                       f"rounded {args.rounding} to {places} decimals = {expect} (off by {stated_conv - expect})")
        if bad:
            fails.extend(f"{tag}: {b}" for b in bad)
        else:
            clean += 1
            print(f"  ok   {tag}: {amount} {frm} -> {stated_conv} {to} at {rate.normalize()} ({rdate})")

    print(f"checked and fine: {clean} of {len(rows)} conversions")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    print("note: amounts are checked against your rates file only; which rate a standard or tax rule requires is not checked")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} conversion(s) or rate(s) could not be checked; they are not a pass")
        return 2
    print(f"RESULT pass: {len(rows)} conversions use the stated rates and recompute with {args.rounding} rounding")
    return 0


if __name__ == "__main__":
    sys.exit(main())
