#!/usr/bin/env python3
"""Check a rent roll by dates and arithmetic: lease dates, overlapping leases, annual rent, occupancy and expiries. Read-only.

  rent_roll_check.py rent-roll.csv --as-of 2026-12-10
  rent_roll_check.py rent-roll.csv --units units.csv --days 60 --as-of 2026-12-10
  rent_roll_check.py rent-roll.csv --total-units 12 --occupied 10 --vacant 2
  rent_roll_check.py rent-roll.csv --map unit="Apt #" --map lease_end="Expires"

The rent roll is a CSV with one row per lease (past, current or future), plus rows for vacant units:
a row whose status is a vacant word (references/rent-roll-defaults.json), or a row with no tenant and no lease dates.

What it checks:
  dates       each lease has a start and an end date, and the start is before the end
  overlap     no two leases on the same unit cover the same day (end dates count as the last day of the lease)
  rent        monthly rent x 12 = the stated annual rent, within --tolerance (only where an annual column exists)
  occupancy   on --as-of, a unit is occupied when a lease covers that day. A unit with no current lease is to be
              listed vacant; a unit listed vacant is to have no current lease. With --units, every unit in the
              unit list is on the rent roll and every unit on the rent roll is in the unit list.
  totals      --total-units, --occupied and --vacant (the totals stated on the report) match the counts worked out
  expiring    current leases ending within --days of --as-of are listed for information; they do not fail the check

Without --units or --total-units the unit list is unknown, so a unit missing from the rent roll altogether
cannot be found: that is reported as not verified.

It checks the rent roll against itself and the unit list you give. It does not read the leases, and it is not
legal, valuation or accounting advice.

Dates are YYYY-MM-DD unless --date-format is given. Amounts may carry a currency sign and thousands commas.
Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: unit tenant lease_start lease_end monthly_rent annual_rent status.

Exit codes: 0 = pass, 1 = fail (bad dates, an overlap, wrong annual rent, occupancy or totals that do not match),
            2 = not verified (a date or amount missing or unreadable, no unit list) or blocked (file missing,
                no unit column, no rows). The last line printed is the result.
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
DEFAULTS_FILE = HERE.parent / "references" / "rent-roll-defaults.json"

ALIASES = {
    "unit": ["unit", "unit_no", "unit_number", "unit_id", "apt", "apartment", "suite", "space", "door"],
    "tenant": ["tenant", "tenant_name", "lessee", "resident", "occupant", "name"],
    "lease_start": ["lease_start", "start", "start_date", "lease_from", "commencement", "commencement_date", "move_in",
                    "lease_start_date"],
    "lease_end": ["lease_end", "end", "end_date", "lease_to", "expiry", "expiration", "expiry_date",
                  "expiration_date", "lease_expiration", "lease_end_date"],
    "monthly_rent": ["monthly_rent", "rent", "monthly", "base_rent", "rent_monthly", "monthly_base_rent",
                     "current_rent"],
    "annual_rent": ["annual_rent", "annual", "yearly_rent", "rent_annual", "annual_base_rent", "annualized_rent"],
    "status": ["status", "occupancy", "occupancy_status", "unit_status"],
}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def money(text):
    """Parse an amount; None if empty, ValueError if unreadable."""
    if text is None or str(text).strip() == "":
        return None
    s = re.sub(r"^[^\d\-\(\.]+", "", str(text).strip()).replace(",", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    try:
        value = Decimal(s.strip("()"))
    except InvalidOperation:
        raise ValueError(text)
    return -value if neg else value


def map_headers(headers, mapping):
    found, normed = {}, {norm(h): h for h in headers}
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


def load_defaults():
    out = {"expiring_days": 90, "rent_tolerance": "0.01",
           "vacant_words": ["vacant", "empty", "available", "unoccupied", "unleased"]}
    try:
        data = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))
        for k in out:
            if isinstance(data.get(k), dict) and "value" in data[k]:
                out[k] = data[k]["value"]
    except (OSError, ValueError):
        pass
    return out


def read_units(path):
    """A CSV with a unit column, or a plain list with one unit per line."""
    text = path.read_text(encoding="utf-8-sig")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    first = lines[0]
    if "," in first or norm(first) in ALIASES["unit"]:
        rows = list(csv.DictReader(lines))
        headers = list(rows[0].keys()) if rows else next(csv.reader([first]))
        cols = map_headers(headers, {})
        key = cols.get("unit") or headers[0]
        return [(r.get(key) or "").strip() for r in rows if (r.get(key) or "").strip()]
    return [ln.strip() for ln in lines]


def main():
    defaults = load_defaults()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("rentroll", help="the rent roll as a CSV, one row per lease or vacant unit")
    p.add_argument("--units", help="the unit list: a CSV with a unit column, or one unit per line")
    p.add_argument("--as-of", help="the date occupancy and expiries are worked out on (default today), YYYY-MM-DD")
    p.add_argument("--days", type=int, default=int(defaults["expiring_days"]),
                   help=f"list current leases ending within this many days (default {defaults['expiring_days']})")
    p.add_argument("--total-units", type=int, help="total units stated on the report")
    p.add_argument("--occupied", type=int, help="occupied units stated on the report")
    p.add_argument("--vacant", type=int, help="vacant units stated on the report")
    p.add_argument("--tolerance", default=str(defaults["rent_tolerance"]),
                   help=f"largest monthly x 12 vs annual difference accepted as rounding (default {defaults['rent_tolerance']})")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the dates (default %%Y-%%m-%%d)")
    args = p.parse_args()

    src = pathlib.Path(args.rentroll)
    if not src.is_file():
        print(f"blocked: {src} does not exist or is not a file")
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
    try:
        as_of = datetime.date.fromisoformat(args.as_of) if args.as_of else datetime.date.today()
    except ValueError:
        print(f"blocked: --as-of {args.as_of!r} is not YYYY-MM-DD")
        return 2
    if args.days < 0:
        print("blocked: --days is negative")
        return 2
    try:
        tol = Decimal(args.tolerance)
    except InvalidOperation:
        print(f"blocked: --tolerance {args.tolerance!r} is not a number")
        return 2
    vacant_words = {str(w).strip().lower() for w in defaults["vacant_words"]}

    try:
        with open(src, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    cols = map_headers(headers, mapping)
    if "unit" not in cols:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print("blocked: no unit column found; name it with --map unit=<header>")
        return 2
    if "lease_start" not in cols and "lease_end" not in cols:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print("blocked: no lease start or end column found; name them with --map lease_start=<header> --map lease_end=<header>")
        return 2

    unit_list = None
    if args.units:
        up = pathlib.Path(args.units)
        if not up.is_file():
            print(f"blocked: unit list {up} does not exist")
            return 2
        try:
            unit_list = read_units(up)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read the unit list {up}: {exc}")
            return 2
        if not unit_list:
            print(f"blocked: the unit list {up} has no units")
            return 2

    def get(row, c):
        return (row.get(cols[c]) or "").strip() if c in cols else ""

    def parse_date(text):
        if not text:
            return None
        return datetime.datetime.strptime(text, args.date_format).date()

    fails, unverified, warns, info, fine = [], [], [], [], []
    leases, vacant_rows, units_seen, unclear_units = [], {}, [], set()
    for i, row in enumerate(rows, 2):
        unit = get(row, "unit")
        if not unit:
            if any((v or "").strip() for v in row.values()):
                warns.append(f"row {i}: no unit, row skipped")
            continue
        if unit not in units_seen:
            units_seen.append(unit)
        status = get(row, "status").lower()
        tenant, s_txt, e_txt = get(row, "tenant"), get(row, "lease_start"), get(row, "lease_end")
        marked_vacant = status in vacant_words or (not tenant and not s_txt and not e_txt)
        if marked_vacant:
            vacant_rows.setdefault(unit, []).append(i)
            if not (s_txt or e_txt):
                continue
            # a row marked vacant that still carries lease dates: the lease is read too, so a current one shows up
        where = f"row {i} unit {unit}" + (f" ({tenant})" if tenant else "")
        start = end = None
        try:
            start = parse_date(s_txt)
        except ValueError:
            unverified.append(f"{where}: unreadable lease start {s_txt!r}")
        try:
            end = parse_date(e_txt)
        except ValueError:
            unverified.append(f"{where}: unreadable lease end {e_txt!r}")
        if not s_txt:
            unverified.append(f"{where}: no lease start date")
        if not e_txt:
            unverified.append(f"{where}: no lease end date (month-to-month or holdover?); its occupancy and expiry are not checked")
        ok_dates = start is not None and end is not None
        if ok_dates and start >= end:
            fails.append(f"{where}: lease start {start} is not before lease end {end}")
            ok_dates = False
        if not ok_dates:
            unclear_units.add(unit)
        # rent
        try:
            monthly, annual = money(get(row, "monthly_rent")), money(get(row, "annual_rent"))
        except ValueError as exc:
            unverified.append(f"{where}: unreadable rent amount {exc}")
            monthly = annual = None
        else:
            if "monthly_rent" in cols and monthly is None and not marked_vacant:
                unverified.append(f"{where}: no monthly rent")
            if "annual_rent" in cols:
                if monthly is not None and annual is None:
                    unverified.append(f"{where}: no annual rent, so monthly x 12 is not checked")
                elif monthly is not None and annual is not None:
                    expect = (monthly * 12).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    diff = abs(annual - expect)
                    if diff > tol:
                        fails.append(f"{where}: monthly rent {monthly} x 12 = {expect}, but the annual rent says {annual} (off by {diff})")
                    elif diff:
                        info.append(f"{where}: annual {annual} vs {expect}, a rounding difference within {tol}")
        leases.append({"unit": unit, "where": where, "start": start, "end": end, "ok": ok_dates, "row": i})

    if not units_seen:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no rows with a unit in {src}")
        return 2

    print(f"rent roll check: {len(rows)} rows, {len(leases)} leases, {len(units_seen)} units from {src}")
    print(f"as of {as_of}; expiring window {args.days} days; rent tolerance {tol}; "
          f"unit list: {args.units or ('count ' + str(args.total_units) if args.total_units is not None else 'not given')}")
    if "annual_rent" not in cols:
        info.append("no annual rent column; monthly x 12 not compared")

    # overlaps per unit
    by_unit = {}
    for ls in leases:
        if ls["ok"]:
            by_unit.setdefault(ls["unit"], []).append(ls)
    overlaps = 0
    for unit, ls_list in by_unit.items():
        ls_list.sort(key=lambda x: x["start"])
        for a_i, a in enumerate(ls_list):
            for b in ls_list[a_i + 1:]:
                if b["start"] <= a["end"]:
                    overlaps += 1
                    last = min(a["end"], b["end"])
                    fails.append(f"unit {unit}: leases overlap from {b['start']} to {last} "
                                 f"(row {a['row']} {a['start']}..{a['end']} and row {b['row']} {b['start']}..{b['end']})")
    if not overlaps:
        fine.append(f"no overlapping leases across {len(by_unit)} units with dated leases")

    # occupancy on as_of
    current = {}
    for ls in leases:
        if ls["ok"] and ls["start"] <= as_of <= ls["end"]:
            current.setdefault(ls["unit"], []).append(ls)
    occupied, vacant = [], []
    for unit in units_seen:
        if unit in current:
            occupied.append(unit)
            if unit in vacant_rows:
                fails.append(f"unit {unit}: listed vacant (row {', '.join(map(str, vacant_rows[unit]))}) but a lease covers {as_of} "
                             f"({current[unit][0]['where']})")
        elif unit in vacant_rows:
            vacant.append(unit)
        elif unit in unclear_units:
            unverified.append(f"unit {unit}: occupancy on {as_of} not worked out (a lease date is missing, unreadable or wrong)")
        else:
            vacant.append(unit)
            fails.append(f"unit {unit}: no lease covers {as_of}, but the unit is not listed vacant")

    total = len(units_seen)
    if unit_list is not None:
        listed = set(unit_list)
        dups = sorted({u for u in unit_list if unit_list.count(u) > 1})
        for u in dups:
            warns.append(f"unit list names {u} more than once")
        missing = [u for u in unit_list if u not in units_seen]
        extra = [u for u in units_seen if u not in listed]
        for u in dict.fromkeys(missing):
            fails.append(f"unit {u}: in the unit list but not on the rent roll")
        for u in extra:
            fails.append(f"unit {u}: on the rent roll but not in the unit list")
        if not missing and not extra:
            fine.append(f"rent roll units match the unit list ({len(listed)} units)")
        total = len(listed)
        vacant_all = vacant + [u for u in dict.fromkeys(missing)]
    else:
        vacant_all = vacant
        if args.total_units is None:
            unverified.append("no unit list (--units) or unit count (--total-units): a unit missing from the rent roll altogether cannot be found")
    if args.total_units is not None:
        if args.total_units != total:
            fails.append(f"total units stated {args.total_units}, but the {'unit list has' if unit_list is not None else 'rent roll has'} {total}")
        else:
            fine.append(f"total units {total} as stated")
    if args.occupied is not None:
        if args.occupied != len(occupied):
            fails.append(f"occupied units stated {args.occupied}, but {len(occupied)} have a lease on {as_of}: {', '.join(occupied) or 'none'}")
        else:
            fine.append(f"occupied units {len(occupied)} as stated")
    if args.vacant is not None:
        if args.vacant != len(vacant_all):
            fails.append(f"vacant units stated {args.vacant}, but {len(vacant_all)} have no lease on {as_of}: {', '.join(vacant_all) or 'none'}")
        else:
            fine.append(f"vacant units {len(vacant_all)} as stated")
    pct = (Decimal(len(occupied)) * 100 / total).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) if total else Decimal(0)
    print(f"occupancy on {as_of}: {len(occupied)} occupied, {len(vacant_all)} vacant of {total} units ({pct}%)")
    print(f"  vacant: {', '.join(vacant_all) or 'none'}")

    # expiring
    horizon = as_of + datetime.timedelta(days=args.days)
    expiring = sorted((ls for ls in leases if ls["ok"] and ls["start"] <= as_of <= ls["end"] <= horizon),
                      key=lambda x: x["end"])
    for ls in expiring:
        info.append(f"{ls['where']}: lease ends {ls['end']}, {(ls['end'] - as_of).days} days after {as_of}")
    print(f"leases ending within {args.days} days (by {horizon}): {len(expiring)}")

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
    print("note: checked against the rent roll itself and the unit list given; the leases themselves were not read")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; the rent roll is not a pass")
        return 2
    print(f"RESULT pass: {len(leases)} leases on {total} units, dates, rents and occupancy check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
