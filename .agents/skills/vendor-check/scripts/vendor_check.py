#!/usr/bin/env python3
"""Check a list of tools and subscriptions: cost per month, renewals coming up, unused seats, overlapping tools. Read-only.

  vendor_check.py tools.csv --usage seat-usage.csv --as-of 2026-12-10
  vendor_check.py tools.csv --skip-seats --days 60
  vendor_check.py tools.csv --usage seats.csv --map price="Cost" --map active="Active users"
  vendor_check.py tools.csv --usage seats.csv --out costs.csv      writes a NEW csv of monthly costs

What it checks, per tool (one row per tool in tools.csv):
  cost       price per month: the price divided by the months in the billing period (month 1, quarter 3,
             half-year 6, year 12), times the seats when the price is per seat. Totals per currency;
             no currency is converted.
  renewals   a renewal date within --days of --as-of (a decision is due), or already before --as-of (the date
             in the file is stale or the tool renewed without a decision)
  seats      purchased seats against active seats in the --usage file: unused seats at or above --unused-min
             fail, with their cost per month when the price is per seat. More active than purchased is a warning.
  overlap    two or more tools in the same category (two video-call tools, two password managers), and the
             same tool listed twice. --allow-overlap CATEGORY accepts a category the user keeps on purpose.
Rows whose status is cancelled, canceled, ended or inactive are skipped and listed.

Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names (tools file): tool category vendor price period pricing seats renewal currency owner status.
Canonical names (usage file): tool active.
pricing: "per seat", "per user", "seat", "yes" mean the price is per seat; anything else means one price for all.
Without a pricing column every price is read as the whole subscription price, and the script says so.
Defaults for --days and --unused-min come from references/defaults.json (unverified starting values).

Exit codes: 0 = pass, 1 = fail (a renewal due or passed, unused seats, an overlap, a tool listed twice),
            2 = not verified (a price, period, seat count or renewal date it could not read, a tool missing
                from the usage file, seats not checked) or blocked (no file, no rows, columns it cannot map,
                an --out file that already exists). The last line printed is the result.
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
DEFAULTS_FILE = HERE.parent / "references" / "defaults.json"
CENT = Decimal("0.01")

ALIASES = {
    "tool": ["tool", "tool_name", "name", "product", "service", "app", "subscription", "software"],
    "category": ["category", "type", "function", "kind", "use"],
    "vendor": ["vendor", "supplier", "provider", "company"],
    "price": ["price", "cost", "amount", "fee", "list_price", "price_per_period", "price_per_seat"],
    "period": ["billing_period", "period", "billing", "billing_cycle", "cycle", "frequency", "term", "billed"],
    "pricing": ["pricing", "pricing_model", "per_seat", "price_basis", "basis", "price_type"],
    "seats": ["seats", "licenses", "licences", "seat_count", "purchased_seats", "seats_purchased", "quantity", "qty"],
    "renewal": ["renewal_date", "renewal", "renews", "renews_on", "next_renewal", "contract_end", "end_date"],
    "currency": ["currency", "ccy", "curr"],
    "owner": ["owner", "admin", "contact", "team"],
    "status": ["status", "state"],
}
USAGE_ALIASES = {
    "tool": ALIASES["tool"],
    "active": ["active", "active_seats", "used_seats", "seats_used", "active_users", "used", "in_use"],
}
PERIODS = {
    "month": 1, "monthly": 1, "mo": 1, "m": 1, "per_month": 1, "1_month": 1,
    "quarter": 3, "quarterly": 3, "q": 3, "3_months": 3,
    "half_year": 6, "semiannual": 6, "semi_annual": 6, "6_months": 6, "biannual": 6,
    "year": 12, "yearly": 12, "annual": 12, "annually": 12, "yr": 12, "y": 12, "12_months": 12, "per_year": 12,
}
PER_SEAT = {"per_seat", "seat", "seats", "per_user", "user", "per_licence", "per_license", "yes", "y", "true", "1"}
SKIP_STATUS = {"cancelled", "canceled", "ended", "inactive", "terminated"}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def money(text):
    """Parse an amount; None if empty, ValueError if unreadable."""
    if text is None or str(text).strip() == "":
        return None
    s = re.sub(r"^[^\d\-\.]+", "", str(text).strip()).replace(",", "").replace(" ", "")
    s = re.sub(r"[^\d\.]+$", "", s) if not s.endswith(".") else s
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(text)


def whole(text):
    if text is None or str(text).strip() == "":
        return None
    try:
        value = Decimal(str(text).strip().replace(",", ""))
    except InvalidOperation:
        raise ValueError(text)
    if value != value.to_integral_value() or value < 0:
        raise ValueError(text)
    return int(value)


def map_headers(headers, aliases, mapping):
    found, normed = {}, {norm(h): h for h in headers}
    for canon, actual in mapping.items():
        if canon not in aliases:
            continue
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


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), [r for r in reader if any((v or "").strip() for v in r.values())]


def load_defaults():
    try:
        data = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))
        return {k: v for k, v in data.items() if isinstance(v, dict) and "value" in v}
    except (OSError, ValueError):
        return {}


def q(d):
    return d.quantize(CENT, ROUND_HALF_UP)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tools", help="CSV with one row per tool or subscription")
    ap.add_argument("--usage", help="CSV of active seats per tool (columns: tool, active)")
    ap.add_argument("--skip-seats", action="store_true", help="do not check seats (say so in the report)")
    ap.add_argument("--as-of", help="date for the renewal window, YYYY-MM-DD (default: today)")
    ap.add_argument("--days", type=int, help="renewal window in days (default from references/defaults.json)")
    ap.add_argument("--unused-min", type=int, help="unused seats per tool that count as a finding (default from references)")
    ap.add_argument("--allow-overlap", action="append", default=[], metavar="CATEGORY",
                    help="a category where more than one tool is kept on purpose (repeatable)")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    ap.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the renewal dates")
    ap.add_argument("--out", help="write a NEW csv of tool, currency, monthly cost; refuses to overwrite")
    args = ap.parse_args()

    defaults = load_defaults()
    src = pathlib.Path(args.tools)
    if not src.is_file():
        print(f"blocked: {src} does not exist")
        return 2
    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = m.split("=", 1)
        k = norm(k)
        if k not in ALIASES and k not in USAGE_ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(list(ALIASES) + ['active'])}")
            return 2
        mapping[k] = v
    if args.as_of:
        try:
            as_of = datetime.date.fromisoformat(args.as_of)
        except ValueError:
            print(f"blocked: --as-of {args.as_of!r} is not YYYY-MM-DD")
            return 2
    else:
        as_of = datetime.date.today()
    out_path = pathlib.Path(args.out) if args.out else None
    if out_path and out_path.exists():
        print(f"blocked: {out_path} already exists; this script never overwrites a file, pick a new name")
        return 2

    unverified_defaults = []
    days = args.days
    if days is None:
        d = defaults.get("renewal_window_days", {"value": 30, "verified": False})
        days = int(d["value"])
        if not d.get("verified"):
            unverified_defaults.append(f"renewal window {days} days")
    unused_min = args.unused_min
    if unused_min is None:
        d = defaults.get("unused_seats_min", {"value": 1, "verified": False})
        unused_min = int(d["value"])
        if not d.get("verified"):
            unverified_defaults.append(f"unused seats at or above {unused_min}")
    if days < 0 or unused_min < 1:
        print("blocked: --days must be 0 or more and --unused-min 1 or more")
        return 2

    try:
        headers, rows = read_csv(src)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    cols = map_headers(headers, ALIASES, mapping)
    missing = [c for c in ("tool", "price", "period") if c not in cols]
    if missing:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no {', '.join(missing)} column found; name it with --map {missing[0]}=<header>")
        return 2
    if not rows:
        print(f"blocked: no tools found in {src}")
        return 2

    usage, usage_rows = None, 0
    if args.usage and not args.skip_seats:
        up = pathlib.Path(args.usage)
        if not up.is_file():
            print(f"blocked: usage file {up} does not exist")
            return 2
        try:
            uh, urows = read_csv(up)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read {up}: {exc}")
            return 2
        ucols = map_headers(uh, USAGE_ALIASES, mapping)
        if "tool" not in ucols or "active" not in ucols:
            print(f"usage columns seen: {', '.join(uh) or '(none)'}")
            print("blocked: the usage file needs a tool and an active-seats column; name them with --map active=<header>")
            return 2
        usage = {}
        for r in urows:
            usage[norm(r.get(ucols["tool"], ""))] = (r.get(ucols["tool"], "").strip(), r.get(ucols["active"], ""))
        usage_rows = len(urows)

    get = lambda r, c: (r.get(cols[c]) or "").strip() if c in cols else ""
    fails, notver, warns, infos = [], [], [], []
    if "pricing" not in cols:
        infos.append("no pricing column: every price is read as the whole subscription price, not per seat")

    print(f"checked: {src} ({len(rows)} rows), as of {as_of}, renewal window {days} days, "
          f"unused seats at or above {unused_min}")
    if unverified_defaults:
        print(f"note: unverified starting values from references/defaults.json: {'; '.join(unverified_defaults)}")

    live, seen, totals, out_rows = [], {}, {}, []
    for i, r in enumerate(rows, start=2):
        name = get(r, "tool")
        if not name:
            notver.append(f"row {i}: no tool name; row not checked")
            continue
        status = norm(get(r, "status"))
        if status in SKIP_STATUS:
            infos.append(f"{name}: status {get(r, 'status')}, skipped")
            continue
        key = norm(name)
        if key in seen:
            fails.append(f"{name}: listed twice (rows {seen[key]} and {i}); its cost may be counted twice")
        else:
            seen[key] = i
        cur = get(r, "currency").upper() or "(no currency)"
        per_seat = norm(get(r, "pricing")) in PER_SEAT
        try:
            price = money(get(r, "price"))
        except ValueError:
            price = None
            notver.append(f"{name}: price {get(r, 'price')!r} is unreadable; cost not counted")
        else:
            if price is None:
                notver.append(f"{name}: no price; cost not counted")
            elif price < 0:
                notver.append(f"{name}: price {get(r, 'price')!r} is negative (a credit?); cost not counted")
                price = None
        months = PERIODS.get(norm(get(r, "period")))
        if months is None:
            notver.append(f"{name}: billing period {get(r, 'period')!r} is not month, quarter, half-year or year; "
                          f"cost not counted")
        try:
            seats = whole(get(r, "seats"))
        except ValueError:
            seats = None
            notver.append(f"{name}: seat count {get(r, 'seats')!r} is not a whole number")
        monthly = None
        if price is not None and months is not None:
            if per_seat and seats is None:
                notver.append(f"{name}: priced per seat but no seat count; cost not counted")
            else:
                monthly = q(price * (seats if per_seat else 1) / months)
                totals[cur] = totals.get(cur, Decimal("0")) + monthly
                basis = f"{price} x {seats} seats" if per_seat else f"{price}"
                print(f"cost  {name}: {basis} per {months} month(s) = {monthly} {cur} a month")
                out_rows.append({"tool": name, "currency": cur, "monthly_cost": str(monthly)})

        renewal = get(r, "renewal")
        if "renewal" not in cols or not renewal:
            notver.append(f"{name}: no renewal date")
        else:
            try:
                when = datetime.datetime.strptime(renewal, args.date_format).date()
            except ValueError:
                notver.append(f"{name}: renewal date {renewal!r} does not match {args.date_format}")
            else:
                gap = (when - as_of).days
                if gap < 0:
                    fails.append(f"{name}: renewal date {when} passed {-gap} days before {as_of}; "
                                 f"it renewed or the file is out of date")
                elif gap <= days:
                    fails.append(f"{name}: renews {when}, in {gap} days (within {days}); decide keep, cut or "
                                 f"renegotiate before then")

        if usage is not None and seats is not None:
            hit = usage.get(key)
            if hit is None:
                notver.append(f"{name}: not in the usage file; seats not checked")
            else:
                try:
                    active = whole(hit[1])
                except ValueError:
                    active = None
                if active is None:
                    notver.append(f"{name}: active seats {hit[1]!r} unreadable; seats not checked")
                elif active > seats:
                    warns.append(f"{name}: {active} active but {seats} purchased; check the seat count")
                else:
                    unused = seats - active
                    if unused >= unused_min:
                        cost = ""
                        if per_seat and price is not None and months is not None:
                            cost = f", {q(price * unused / months)} {cur} a month"
                        fails.append(f"{name}: {unused} unused seats ({active} active of {seats}){cost}")
                    else:
                        print(f"seats {name}: {active} active of {seats}")
        cat = norm(get(r, "category"))
        live.append((name, cat, get(r, "category"), monthly, cur))

    if usage is not None:
        names = {norm(n) for n, *_ in live}
        for k, (shown, _) in usage.items():
            if k and k not in names:
                warns.append(f"{shown}: in the usage file but not in the tools list")
    elif args.skip_seats:
        infos.append("seats not checked: --skip-seats given")
    elif any(r for r in rows if get(r, "seats")):
        notver.append("seats: no --usage file, so unused seats were not checked (give --usage or --skip-seats)")

    allowed = {norm(c) for c in args.allow_overlap}
    groups = {}
    for name, cat, shown, monthly, cur in live:
        if not cat:
            warns.append(f"{name}: no category; not compared for overlap")
            continue
        groups.setdefault(cat, {"shown": shown, "tools": []})["tools"].append((name, monthly, cur))
    for cat, g in sorted(groups.items()):
        distinct = sorted({n for n, *_ in g["tools"]}, key=str.lower)
        if len(distinct) < 2:
            continue
        spend = ", ".join(f"{n} {m if m is not None else '?'} {c}" for n, m, c in g["tools"])
        if cat in allowed:
            infos.append(f"category {g['shown']}: {len(distinct)} tools kept on purpose ({spend})")
        else:
            fails.append(f"category {g['shown']}: {len(distinct)} tools for one job ({spend} a month)")

    for cur, total in sorted(totals.items()):
        print(f"total {total} {cur} a month ({q(total * 12)} {cur} a year) across tools with a readable price")
    if len(totals) > 1:
        infos.append(f"{len(totals)} currencies; totals are per currency, nothing converted")
    if usage is not None:
        print(f"usage: {usage_rows} rows read from {args.usage}")
    for line in infos:
        print(f"INFO {line}")
    for line in warns:
        print(f"WARN {line}")
    for line in fails:
        print(f"FAIL {line}")
    for line in notver:
        print(f"NOT VERIFIED {line}")
    print(f"{len(live)} tools checked, {len(fails)} findings, {len(notver)} not verified")

    if out_path:
        try:
            with open(out_path, "x", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=["tool", "currency", "monthly_cost"])
                w.writeheader()
                w.writerows(out_rows)
            print(f"wrote {out_path}")
        except FileExistsError:
            print(f"blocked: {out_path} already exists; this script never overwrites a file")
            return 2

    if fails:
        print(f"RESULT fail: {len(fails)} findings ({fails[0]})")
        return 1
    if notver:
        print(f"RESULT not verified: {len(notver)} items ({notver[0]})")
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
