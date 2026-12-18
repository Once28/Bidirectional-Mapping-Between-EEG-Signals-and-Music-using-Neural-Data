#!/usr/bin/env python3
"""Check a cap table by arithmetic: class totals, the option pool, vesting, fully diluted ownership and round maths.

  cap_table.py holdings.csv                                     the table on its own
  cap_table.py holdings.csv --summary summary.json              compare with stated totals and percentages
  cap_table.py holdings.csv --as-of 2026-12-31                  vesting worked out on this date (default: today)
  cap_table.py holdings.csv --summary s.json --rounds rounds.csv [--pool-in-pre] [--json NEW_FILE]

Holdings CSV, one row per grant or holding. Columns are found by name (--map field=Header overrides):
  holder            who holds it (required)
  class             common, a preferred series ("Series A Preferred"), option, warrant, SAFE, note
  shares            shares held, or options or warrants granted (required; also "quantity", "granted", "options")
  exercised         options exercised (optional)
  vesting_start     date vesting starts (optional)
  cliff_months      months before anything vests (optional)
  vesting_months    total vesting period in months (optional)
  vested            vested amount the table states (optional; compared with the computed one)
  investment        money in, for a SAFE or note (optional)
  conversion_price  price per share a SAFE or note converts at (optional)

Summary JSON (all keys optional):
  {"authorised": {"common": 10000000, "Series A Preferred": 3000000},
   "issued": {"common": 8000000}, "option_pool": 1500000, "fully_diluted": 11500000,
   "ownership": {"Founder A": 40.0}}            percentages of fully diluted shares

Rounds CSV, modelled in order on top of the table as it stands (a pro forma):
  round, pre_money, investment, price_per_share, new_shares, post_money, pool_topup
  price = pre-money / pre-round fully diluted shares (with the pool top-up when --pool-in-pre);
  new shares = investment / price, rounded down to whole shares; post-money = pre-money + investment.
  The stated price, new shares and post-money are compared when given.

What it checks:
  - shares per class add up to the stated issued figure; issued is not above authorised
  - options granted are not above the option pool; exercised is not above granted
  - vesting on --as-of: nothing before the cliff, then monthly straight-line to vesting_months; the stated
    vested figure must match
  - fully diluted shares = shares + options and warrants granted + unallocated pool + converted SAFEs;
    each holder's percentage is shown, the percentages add to 100, and stated percentages must match
    within --tolerance percentage points
  - a SAFE or note without investment and conversion_price is not converted and not guessed: not verified

End states (the last line printed):
  RESULT pass               every check ran and matched
  RESULT fail: ...          a total, the pool, exercised options, vesting, a percentage or round maths is wrong
  RESULT not verified: ...  a SAFE or note without conversion terms, unreadable rows, vesting rows with no
                            start date; the rest is still checked
  blocked: ...              no holder or shares column, an unreadable file, bad summary JSON, --json file exists
Exit codes: 0 pass, 1 fail, 2 not verified or blocked.

This is arithmetic on the user's own table. It is not legal or tax advice; counsel signs off.
"""
import argparse
import csv
import datetime
import decimal
import json
import os
import pathlib
import re
import sys

D = decimal.Decimal
decimal.getcontext().prec = 40
DEFAULTS = pathlib.Path(__file__).resolve().parent.parent / "references" / "defaults.json"

FIELDS = {
    "holder": ["holder", "name", "shareholder", "stakeholder", "holder name", "owner"],
    "class": ["class", "share class", "security", "type", "instrument"],
    "shares": ["shares", "quantity", "qty", "granted", "options", "number", "shares granted", "options granted", "amount of shares"],
    "exercised": ["exercised", "options exercised"],
    "vesting_start": ["vesting_start", "vesting start", "vest start", "start date", "grant date", "vesting commencement"],
    "cliff_months": ["cliff_months", "cliff months", "cliff"],
    "vesting_months": ["vesting_months", "vesting months", "vesting period", "vesting"],
    "vested": ["vested", "vested shares", "stated vested"],
    "investment": ["investment", "amount invested", "invested", "principal"],
    "conversion_price": ["conversion_price", "conversion price", "conversion"],
}
ROUND_FIELDS = {
    "round": ["round", "name"],
    "pre_money": ["pre_money", "pre-money", "pre money", "premoney"],
    "investment": ["investment", "amount", "raise", "new money"],
    "price_per_share": ["price_per_share", "price per share", "price", "pps"],
    "new_shares": ["new_shares", "new shares", "shares issued"],
    "post_money": ["post_money", "post-money", "post money", "postmoney"],
    "pool_topup": ["pool_topup", "pool top-up", "pool top up", "option pool top-up", "pool increase"],
}
DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y", "%d %b %Y", "%b %d %Y"]
POOL = "Unallocated pool"


def blocked(text):
    print(f"blocked: {text}")
    return 2


def load_defaults():
    data = json.loads(DEFAULTS.read_text(encoding="utf-8"))
    return {k: v["value"] for k, v in data.items() if isinstance(v, dict) and "value" in v}


def num(text):
    """Decimal from a cell, None for empty; raises ValueError for text that is not a number."""
    raw = (text or "").strip()
    if not raw:
        return None
    raw = re.sub(r"[\s,$€£₹%]", "", raw)
    try:
        return D(raw)
    except decimal.InvalidOperation as exc:
        raise ValueError(f"'{text}' is not a number") from exc


def parse_date(text):
    raw = (text or "").strip()
    if not raw:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.datetime.strptime(raw, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"'{text}' is not a date")


def whole_months(start, end):
    """Completed whole months from start to end."""
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return max(months, 0)


def kind_of(cls):
    c = cls.lower()
    if "safe" in c or "note" in c or "convertible" in c:
        return "convertible"
    if "option" in c or c in ("esop", "iso", "nso", "rsu"):
        return "option"
    if "warrant" in c:
        return "warrant"
    if "pref" in c or "series" in c or "seed" in c:
        return "preferred"
    return "common"


def map_columns(headers, spec, overrides):
    lowered = {h.strip().lower(): h for h in headers}
    found = {}
    for field, names in spec.items():
        if field in overrides:
            want = overrides[field].strip().lower()
            if want not in lowered:
                raise KeyError(f"--map {field}='{overrides[field]}' is not a column; columns are: {', '.join(headers)}")
            found[field] = lowered[want]
            continue
        for n in names:
            if n in lowered:
                found[field] = lowered[n]
                break
    return found


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)
        return reader.fieldnames or [], rows


def pct(part, whole):
    return (part * 100 / whole) if whole else D(0)


def fmt_int(v):
    return f"{int(v):,}"


def fmt_pct(v):
    return f"{v.quantize(D('0.0001'), rounding=decimal.ROUND_HALF_UP)}%"


def decimals_of(text):
    raw = re.sub(r"[^\d.]", "", text or "")
    return len(raw.split(".")[1]) if "." in raw else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("holdings", help="holdings CSV")
    parser.add_argument("--summary", help="JSON with stated totals, pool, fully diluted count and percentages")
    parser.add_argument("--rounds", help="rounds CSV to model in order on top of the table")
    parser.add_argument("--as-of", help="date for vesting, YYYY-MM-DD (default: today)")
    parser.add_argument("--pool-in-pre", action="store_true", help="a round's pool top-up counts in the pre-money share count")
    parser.add_argument("--tolerance", type=str, help="allowed gap between stated and computed percentages, in percentage points")
    parser.add_argument("--map", action="append", default=[], help="field=Header, to name a column (repeatable)")
    parser.add_argument("--json", help="also write the result to this NEW file (refuses to overwrite)")
    args = parser.parse_args()

    defaults = load_defaults()
    tolerance = D(args.tolerance) if args.tolerance else D(str(defaults["percent_tolerance"]))
    if args.json and os.path.exists(args.json):
        return blocked(f"--json file {args.json} exists; give a new file name")
    path = pathlib.Path(args.holdings)
    if not path.exists():
        return blocked(f"{path} does not exist")
    if path.suffix.lower() in (".xlsx", ".xls", ".numbers"):
        return blocked(f"{path.name} is a spreadsheet; export the cap table sheet to CSV (or run sheet-audit on the workbook first)")
    try:
        as_of = parse_date(args.as_of) if args.as_of else datetime.date.today()
    except ValueError as exc:
        return blocked(f"--as-of: {exc}")
    overrides = {}
    for m in args.map:
        if "=" not in m:
            return blocked(f"--map '{m}' needs the form field=Header")
        k, v = m.split("=", 1)
        overrides[k.strip()] = v.strip()

    try:
        headers, rows = read_csv(path)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return blocked(f"cannot read {path.name}: {exc}")
    try:
        cols = map_columns(headers, FIELDS, overrides)
    except KeyError as exc:
        return blocked(str(exc).strip("'\""))
    missing = [f for f in ("holder", "shares") if f not in cols]
    if missing:
        return blocked(f"no {' or '.join(missing)} column found; columns are: {', '.join(headers)}. "
                       f"Name it with --map {missing[0]}=<Header>")

    summary = {}
    if args.summary:
        try:
            summary = json.loads(pathlib.Path(args.summary).read_text(encoding="utf-8"))
            if not isinstance(summary, dict):
                raise ValueError("top level must be an object")
        except (OSError, ValueError) as exc:
            return blocked(f"summary {args.summary}: {exc}")

    fails, unverified, notes = [], [], []
    holdings = []  # dicts: holder, cls, kind, qty, exercised, line
    print(f"cap table: {path.name}, {len(rows)} rows, vesting as of {as_of.isoformat()}")
    print("This is arithmetic on your own table, not legal or tax advice; counsel signs off.")

    vest_lines = []
    for i, row in enumerate(rows, start=2):
        holder = (row.get(cols["holder"]) or "").strip()
        if not holder and not any((v or "").strip() for v in row.values()):
            continue
        cls = (row.get(cols["class"]) or "common").strip() if "class" in cols else "common"
        kind = kind_of(cls)
        try:
            qty = num(row.get(cols["shares"]))
            vals = {f: num(row.get(cols[f])) for f in ("exercised", "cliff_months", "vesting_months", "vested",
                                                       "investment", "conversion_price") if f in cols}
            start = parse_date(row.get(cols["vesting_start"])) if "vesting_start" in cols else None
        except ValueError as exc:
            unverified.append(f"line {i} ({holder or 'no holder'}): {exc}; row not counted")
            continue
        if not holder:
            unverified.append(f"line {i}: no holder; row not counted")
            continue
        if kind == "convertible":
            inv, cp = vals.get("investment"), vals.get("conversion_price")
            if inv is not None and cp:
                qty = (inv / cp).to_integral_value(rounding=decimal.ROUND_FLOOR)
                notes.append(f"{holder} ({cls}): {inv:,} / {cp} = {fmt_int(qty)} shares on conversion")
            else:
                unverified.append(f"{holder} ({cls}): no investment and conversion price; not converted, left out of fully diluted")
                continue
        if qty is None:
            unverified.append(f"line {i} ({holder}): no share count; row not counted")
            continue
        if qty < 0 or qty != qty.to_integral_value():
            fails.append(f"line {i} ({holder}): share count {qty} is not a whole number of shares")
            continue
        ex = vals.get("exercised") or D(0)
        if kind == "option" and ex > qty:
            fails.append(f"{holder} ({cls}): exercised {fmt_int(ex)} is more than granted {fmt_int(qty)}")
        vm, cliff = vals.get("vesting_months"), vals.get("cliff_months") or D(0)
        if vm:
            if start is None:
                unverified.append(f"{holder} ({cls}): vesting of {vm} months but no start date; vesting not checked")
            else:
                done = whole_months(start, as_of)
                vested = D(0) if done < cliff else (qty * min(D(done), vm) / vm).to_integral_value(rounding=decimal.ROUND_FLOOR)
                line = (f"{holder} ({cls}): {done} whole months since {start.isoformat()}, cliff {cliff}, "
                        f"{vm} months -> vested {fmt_int(vested)} of {fmt_int(qty)}")
                stated = vals.get("vested")
                if stated is not None:
                    if stated != vested:
                        fails.append(f"{holder} ({cls}): table says {fmt_int(stated)} vested, computed {fmt_int(vested)} "
                                     f"on {as_of.isoformat()}")
                        line += f"; table says {fmt_int(stated)}: MISMATCH"
                    else:
                        line += "; matches the table"
                vest_lines.append(line)
                if kind == "option" and ex > vested:
                    notes.append(f"{holder}: exercised {fmt_int(ex)} is more than vested {fmt_int(vested)} (early exercise?)")
        holdings.append({"holder": holder, "cls": cls, "kind": kind, "qty": qty, "exercised": ex})

    if not holdings:
        for f in fails:
            print(f"FAIL {f}")
        for u in unverified:
            print(f"NOT VERIFIED {u}")
        if fails:
            print(f"RESULT fail: no row could be counted; first: {fails[0]}")
            return 1
        return blocked("no readable holdings rows")

    # Totals per class and per kind.
    by_class, by_kind = {}, {}
    for h in holdings:
        by_class[h["cls"]] = by_class.get(h["cls"], D(0)) + h["qty"]
        by_kind[h["kind"]] = by_kind.get(h["kind"], D(0)) + h["qty"]
    print("\nTotals per class:")
    for cls, total in sorted(by_class.items()):
        print(f"  {cls}: {fmt_int(total)}")

    def stated_for(table, cls):
        if not isinstance(table, dict):
            return None
        for key, val in table.items():
            if key.strip().lower() == cls.strip().lower():
                return D(str(val))
        return None

    def computed_for(key):
        for cls, total in by_class.items():
            if cls.strip().lower() == key.strip().lower():
                return total
        if key.strip().lower() in by_kind:
            return by_kind[key.strip().lower()]
        return None

    checks = 0
    for key, val in (summary.get("issued") or {}).items():
        got = computed_for(key)
        checks += 1
        if got is None:
            fails.append(f"summary states {fmt_int(D(str(val)))} issued for '{key}', which is not in the table")
        elif got != D(str(val)):
            fails.append(f"'{key}': table adds up to {fmt_int(got)}, summary states {fmt_int(D(str(val)))} issued")
    for key, val in (summary.get("authorised") or summary.get("authorized") or {}).items():
        got = computed_for(key)
        checks += 1
        if got is not None and got > D(str(val)):
            fails.append(f"'{key}': {fmt_int(got)} issued is more than {fmt_int(D(str(val)))} authorised")

    pool = summary.get("option_pool")
    granted = by_kind.get("option", D(0))
    unallocated = D(0)
    if pool is not None:
        pool = D(str(pool))
        checks += 1
        if granted > pool:
            fails.append(f"options granted {fmt_int(granted)} are more than the option pool {fmt_int(pool)}")
        else:
            unallocated = pool - granted
        print(f"\nOption pool: {fmt_int(pool)}, granted {fmt_int(granted)}, unallocated {fmt_int(unallocated)}")
    elif granted:
        notes.append("no option_pool in the summary: unallocated pool not counted in fully diluted")

    # Fully diluted ownership.
    per_holder = {}
    for h in holdings:
        per_holder[h["holder"]] = per_holder.get(h["holder"], D(0)) + h["qty"]
    if unallocated:
        per_holder[POOL] = unallocated
    fd = sum(per_holder.values())
    print(f"\nFully diluted shares: {fmt_int(fd)} (shares + options and warrants granted + unallocated pool + converted SAFEs)")
    stated_fd = summary.get("fully_diluted")
    if stated_fd is not None:
        checks += 1
        if D(str(stated_fd)) != fd:
            fails.append(f"fully diluted: computed {fmt_int(fd)}, summary states {fmt_int(D(str(stated_fd)))}")
    stated_pct = summary.get("ownership") or {}
    print("Ownership, fully diluted:")
    total_pct = D(0)
    for holder, qty in sorted(per_holder.items(), key=lambda kv: -kv[1]):
        p = pct(qty, fd)
        total_pct += p
        line = f"  {holder}: {fmt_int(qty)} = {fmt_pct(p)}"
        s = stated_for(stated_pct, holder)
        if s is not None:
            checks += 1
            if abs(s - p) > tolerance:
                fails.append(f"{holder}: stated {s}% but {fmt_int(qty)} / {fmt_int(fd)} = {fmt_pct(p)}")
                line += f" (stated {s}%: MISMATCH)"
            else:
                line += f" (stated {s}%: ok)"
        print(line)
    for holder in stated_pct:
        if not any(holder.strip().lower() == h.strip().lower() for h in per_holder):
            fails.append(f"summary states {stated_pct[holder]}% for '{holder}', who is not in the table")
    print(f"  total: {fmt_pct(total_pct)}")
    if abs(total_pct - 100) > D("0.0001"):
        fails.append(f"ownership adds up to {fmt_pct(total_pct)}, not 100%")
    stated_sum = sum((D(str(v)) for v in stated_pct.values()), D(0))
    if stated_pct and abs(stated_sum - 100) > tolerance and len(stated_pct) == len(per_holder):
        fails.append(f"stated percentages add up to {stated_sum}%, not 100%")

    if vest_lines:
        print("\nVesting:")
        for line in vest_lines:
            print(f"  {line}")

    rounds_out = []
    if args.rounds:
        try:
            rheaders, rrows = read_csv(args.rounds)
            rcols = map_columns(rheaders, ROUND_FIELDS, {})
        except (OSError, UnicodeDecodeError, csv.Error, KeyError) as exc:
            return blocked(f"cannot read rounds {args.rounds}: {exc}")
        need = [f for f in ("pre_money", "investment") if f not in rcols]
        if need:
            return blocked(f"rounds file has no {' or '.join(need)} column; columns are: {', '.join(rheaders)}")
        own = dict(per_holder)
        print("\nRounds, modelled in order on top of the table:")
        for i, r in enumerate(rrows, start=2):
            name = (r.get(rcols.get("round", ""), "") or f"round on line {i}").strip()
            try:
                pre = num(r.get(rcols["pre_money"]))
                inv = num(r.get(rcols["investment"]))
                topup = num(r.get(rcols["pool_topup"])) if "pool_topup" in rcols else None
                topup = topup or D(0)
                s_price_raw = r.get(rcols["price_per_share"], "") if "price_per_share" in rcols else ""
                s_price = num(s_price_raw)
                s_new = num(r.get(rcols["new_shares"])) if "new_shares" in rcols else None
                s_post = num(r.get(rcols["post_money"])) if "post_money" in rcols else None
            except ValueError as exc:
                unverified.append(f"{name}: {exc}; round not checked")
                continue
            if pre is None or inv is None or pre <= 0:
                unverified.append(f"{name}: no pre-money or investment; round not checked")
                continue
            before = sum(own.values())
            prior = {h: pct(q, before) for h, q in own.items()}
            if args.pool_in_pre and topup:
                own[POOL] = own.get(POOL, D(0)) + topup
            base = sum(own.values())
            price = pre / base
            new = (inv / price).to_integral_value(rounding=decimal.ROUND_FLOOR)
            post = pre + inv
            print(f"  {name}: price = {pre:,} / {fmt_int(base)} = {price.quantize(D('0.000001'))}; "
                  f"new shares = {inv:,} / price = {fmt_int(new)} (rounded down); post-money = {pre:,} + {inv:,} = {post:,}")
            if s_price is not None:
                checks += 1
                places = decimals_of(s_price_raw)
                if price.quantize(D(1).scaleb(-places), rounding=decimal.ROUND_HALF_UP) != s_price:
                    fails.append(f"{name}: stated price {s_price} but {pre:,} / {fmt_int(base)} = {price.quantize(D('0.000001'))}")
            if s_new is not None:
                checks += 1
                if s_new != new:
                    fails.append(f"{name}: stated {fmt_int(s_new)} new shares but {inv:,} / {price.quantize(D('0.000001'))} = {fmt_int(new)}")
            if s_post is not None:
                checks += 1
                if s_post != post:
                    fails.append(f"{name}: stated post-money {s_post:,} but {pre:,} + {inv:,} = {post:,}")
            own[f"{name} investors"] = own.get(f"{name} investors", D(0)) + new
            if topup and not args.pool_in_pre:
                own[POOL] = own.get(POOL, D(0)) + topup
            after_total = sum(own.values())
            print(f"    fully diluted after: {fmt_int(after_total)}; ownership before -> after:")
            changes = []
            for h, q in sorted(own.items(), key=lambda kv: -kv[1]):
                was = prior.get(h)
                now = pct(q, after_total)
                was_s = fmt_pct(was) if was is not None else "new"
                print(f"      {h}: {was_s} -> {fmt_pct(now)}")
                changes.append({"holder": h, "before": str(was) if was is not None else None, "after": str(now)})
            rounds_out.append({"round": name, "price": str(price), "new_shares": str(new), "post_money": str(post),
                               "ownership": changes})

    if notes:
        print("\nNotes:")
        for n in notes:
            print(f"  {n}")
    if unverified:
        print("\nNOT VERIFIED:")
        for u in unverified:
            print(f"  {u}")
    if fails:
        print("\nFAIL:")
        for f in fails:
            print(f"  {f}")
    if checks == 0 and not vest_lines and not args.rounds:
        print("\nNothing stated to compare: only the table's own sums were checked. Give --summary to check stated figures.")

    if args.json:
        result = {"as_of": as_of.isoformat(), "fully_diluted": str(fd),
                  "ownership": {h: str(pct(q, fd)) for h, q in per_holder.items()},
                  "by_class": {c: str(t) for c, t in by_class.items()}, "rounds": rounds_out,
                  "fail": fails, "not_verified": unverified, "notes": notes}
        try:
            with open(args.json, "x", encoding="utf-8") as fh:
                json.dump(result, fh, indent=2)
            print(f"wrote {args.json}")
        except OSError as exc:
            print(f"could not write {args.json}: {exc}")

    if fails:
        print(f"RESULT fail: {len(fails)} mismatch(es); first: {fails[0]}")
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; first: {unverified[0]}")
        return 2
    print(f"RESULT pass: {len(holdings)} holdings, fully diluted {fmt_int(fd)}, {checks} stated figure(s) matched")
    return 0


if __name__ == "__main__":
    sys.exit(main())
