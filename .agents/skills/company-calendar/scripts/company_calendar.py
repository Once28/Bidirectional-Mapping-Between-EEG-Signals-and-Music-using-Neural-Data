#!/usr/bin/env python3
"""Expand a company's filing, tax, licence and renewal deadlines from a CSV into dates, and list what is overdue,
due soon or has no owner. Read-only.

  company_calendar.py deadlines.csv
  company_calendar.py deadlines.csv --as-of 2026-12-10 --within 30 --horizon 365
  company_calendar.py deadlines.csv --out calendar.ics          (or .csv; a new file, never overwritten)
  company_calendar.py deadlines.csv --map item="Obligation" --map owner="Who"

Columns (found by common names; --map canonical=header names one the script missed):
  item         what is due (required)
  authority    who it is filed with or renewed at (a warning when empty)
  due_date     a date YYYY-MM-DD, or a rule (below); a rule may also sit in a separate `rule` column
  rule         a recurrence rule
  owner        the person or role who does it (empty = fail)
  status       for one-off items: done, filed, paid, renewed, complete, closed = done;
               dropped, n/a, not applicable = the row is skipped
  done_through for recurring items: the due date of the latest occurrence already handled; every occurrence
               due on or before it counts as done

Rules (rule grammar version 1, case does not matter):
  once 2027-03-31                     one date
  yearly 04-30                        every year on that month-day (02-29 falls on 02-28 in other years)
  quarterly 1/15                      month 1, 2 or 3 of each calendar quarter, day 15 (or "last")
  monthly 20                          every month on that day (or "last"; 31 falls on the month's last day)
  every 12 months from 2025-06-01     a fixed cycle from a start date (licences, certificates)

What it checks:
  overdue      an occurrence before --as-of that is not done (one-off: status; recurring: done_through)  FAIL
  owner        every live row names an owner                                                           FAIL
  dates        no row without a date or rule, no impossible date (2026-02-30, yearly 02-30)            FAIL
  recurring rows with past occurrences and no done_through cannot be judged                    NOT VERIFIED
  a rule it cannot read                                                                         NOT VERIFIED
Due within --within days is listed (DUE SOON) for information and does not fail the check. Duplicate rows
and rows with no authority are warnings. Dates are not moved for weekends or public holidays unless
--weekend next is given (Saturday and Sunday move to Monday); holidays are never known to the script.

The CSV is the rule set: the script has no built-in list of any country's statutory deadlines and does not
say whether a date is the legally right one. Not legal or tax advice; a qualified person signs off.

Exit codes: 0 = pass, 1 = fail (overdue, missing owner, missing or impossible date),
            2 = not verified (an unreadable rule, a recurring row with no done_through)
                or blocked (no file, no rows, columns it cannot map, output file exists). The last line is the result.
"""
import argparse
import calendar
import csv
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
DEFAULTS_FILE = HERE.parent / "references" / "defaults.json"

ALIASES = {
    "item": ["item", "name", "obligation", "filing", "task", "deadline", "what"],
    "authority": ["authority", "agency", "regulator", "body", "filed_with", "office", "issuer"],
    "due_date": ["due_date", "due", "date", "next_due", "deadline_date", "due_on"],
    "rule": ["rule", "recurrence", "repeat", "frequency", "schedule", "recurs"],
    "owner": ["owner", "responsible", "assignee", "who", "owned_by"],
    "status": ["status", "state", "done"],
    "done_through": ["done_through", "last_done", "last_filed", "completed_through", "done_up_to"],
}
CANONICAL = list(ALIASES)
DONE = {"done", "filed", "paid", "renewed", "complete", "completed", "closed", "submitted"}
SKIP = {"dropped", "n/a", "na", "not applicable", "not_applicable", "cancelled", "canceled"}
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def load_defaults():
    out = {"within_days": 30, "horizon_days": 365, "lookback_years": 5}
    try:
        data = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))
        for k in out:
            if isinstance(data.get(k), dict) and "value" in data[k]:
                out[k] = int(data[k]["value"])
    except (OSError, ValueError):
        pass
    return out


def parse_date(text):
    """date, or None when empty; ValueError('impossible ...') when shaped like a date but not one."""
    s = (text or "").strip()
    if not s:
        return None
    if not DATE.match(s):
        raise LookupError(s)
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        raise ValueError(f"impossible date {s}")


def last_day(y, m):
    return calendar.monthrange(y, m)[1]


def add_months(y, m, n):
    t = y * 12 + (m - 1) + n
    return t // 12, t % 12 + 1


def parse_rule(text):
    """Return (kind, params) or raise ValueError for an impossible value, LookupError for an unknown rule."""
    s = re.sub(r"\s+", " ", (text or "").strip().lower())
    m = re.match(r"^once (\d{4}-\d{2}-\d{2})$", s)
    if m:
        d = parse_date(m.group(1))
        return "once", {"date": d}
    m = re.match(r"^(?:yearly|annually|annual) (\d{1,2})-(\d{1,2})$", s)
    if m:
        mo, da = int(m.group(1)), int(m.group(2))
        if not 1 <= mo <= 12 or not 1 <= da <= last_day(2024, mo):
            raise ValueError(f"impossible date in rule '{text.strip()}'")
        return "yearly", {"month": mo, "day": da}
    m = re.match(r"^quarterly ([123])/(\d{1,2}|last)$", s)
    if m:
        day = m.group(2)
        if day != "last" and not 1 <= int(day) <= 31:
            raise ValueError(f"impossible day in rule '{text.strip()}'")
        return "quarterly", {"offset": int(m.group(1)), "day": day}
    m = re.match(r"^monthly (\d{1,2}|last)$", s)
    if m:
        day = m.group(1)
        if day != "last" and not 1 <= int(day) <= 31:
            raise ValueError(f"impossible day in rule '{text.strip()}'")
        return "monthly", {"day": day}
    m = re.match(r"^every (\d+) months? from (\d{4}-\d{2}-\d{2})$", s)
    if m:
        n = int(m.group(1))
        if n < 1:
            raise ValueError(f"cycle of 0 months in rule '{text.strip()}'")
        return "every", {"months": n, "start": parse_date(m.group(2))}
    raise LookupError(text.strip())


def occurrences(kind, p, start, end):
    """All dates of the rule in [start, end]; a one-off date is kept however old it is."""
    out = []
    if kind == "once":
        if p["date"] <= end:
            out.append(p["date"])
        return out
    if kind == "yearly":
        for y in range(start.year, end.year + 1):
            d = datetime.date(y, p["month"], min(p["day"], last_day(y, p["month"])))
            if start <= d <= end:
                out.append(d)
        return out
    if kind in ("quarterly", "monthly"):
        y, mo = start.year, start.month
        while (y, mo) <= (end.year, end.month):
            if kind == "monthly" or (mo - 1) % 3 == p["offset"] - 1:
                day = last_day(y, mo) if p["day"] == "last" else min(int(p["day"]), last_day(y, mo))
                d = datetime.date(y, mo, day)
                if start <= d <= end:
                    out.append(d)
            y, mo = add_months(y, mo, 1)
        return out
    if kind == "every":
        s = p["start"]
        k = 0
        while True:
            y, mo = add_months(s.year, s.month, k * p["months"])
            d = datetime.date(y, mo, min(s.day, last_day(y, mo)))
            if d > end:
                break
            if d >= start:
                out.append(d)
            k += 1
        return out
    return out


def shift(d, weekend):
    if weekend == "next" and d.weekday() >= 5:
        return d + datetime.timedelta(days=7 - d.weekday())
    return d


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", type=pathlib.Path, help="the deadlines CSV")
    ap.add_argument("--as-of", help="today's date for overdue and due-soon (default: the system date)")
    ap.add_argument("--within", type=int, help="list dates due within this many days (default from references/defaults.json)")
    ap.add_argument("--horizon", type=int, help="expand dates this many days ahead (default from references/defaults.json)")
    ap.add_argument("--weekend", choices=["keep", "next"], default="keep", help="move Saturday/Sunday dates to Monday")
    ap.add_argument("--map", action="append", default=[], metavar="canonical=header", help="name a column")
    ap.add_argument("--out", type=pathlib.Path, help="write the expanded dates to a NEW .csv or .ics file")
    args = ap.parse_args()
    dflt = load_defaults()
    within = args.within if args.within is not None else dflt["within_days"]
    horizon = args.horizon if args.horizon is not None else dflt["horizon_days"]

    try:
        as_of = datetime.date.fromisoformat(args.as_of) if args.as_of else datetime.date.today()
    except ValueError:
        print(f"blocked: --as-of {args.as_of!r} is not a date YYYY-MM-DD")
        return 2
    if within < 0 or horizon < 0:
        print("blocked: --within and --horizon take a number of days, 0 or more")
        return 2
    if not args.csv.is_file():
        print(f"blocked: {args.csv} does not exist or is not a file")
        return 2
    if args.out is not None:
        if args.out.exists():
            print(f"blocked: {args.out} exists; this script never overwrites a file, pick a new name")
            return 2
        if args.out.suffix.lower() not in (".csv", ".ics"):
            print(f"blocked: --out {args.out} must end in .csv or .ics")
            return 2

    try:
        with open(args.csv, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = [r for r in reader if any((v or "").strip() for v in r.values() if isinstance(v, str))]
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {args.csv}: {exc}")
        return 2

    col = {}
    for spec in args.map:
        if "=" not in spec:
            print(f"blocked: --map {spec!r} is not canonical=header")
            return 2
        k, v = (x.strip() for x in spec.split("=", 1))
        if k not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {' '.join(CANONICAL)}")
            return 2
        if v not in headers:
            print(f"blocked: --map {k}={v!r}: no such column; columns seen: {', '.join(headers)}")
            return 2
        col[k] = v
    normed = {norm(h): h for h in headers}
    for k, names in ALIASES.items():
        if k not in col:
            for n in names:
                if n in normed and normed[n] not in col.values():
                    col[k] = normed[n]
                    break

    print(f"checked: {args.csv} as of {as_of}; due soon = within {within} days; dates expanded {horizon} days ahead")
    print(f"columns used: " + ", ".join(f"{k}={col[k]!r}" for k in CANONICAL if k in col))
    missing = []
    if "item" not in col:
        missing.append("item")
    if "due_date" not in col and "rule" not in col:
        missing.append("due_date or rule")
    if missing:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no {' and no '.join(missing)} column; name it with --map item=\"<header>\" or --map due_date=\"<header>\"")
        return 2
    if not rows:
        print(f"blocked: no deadline rows in {args.csv}")
        return 2
    if "owner" not in col:
        print("note: no owner column; every row counts as missing an owner")

    def get(r, k):
        return (r.get(col[k]) or "").strip() if k in col else ""

    end = as_of + datetime.timedelta(days=horizon)
    back = datetime.date(max(1, as_of.year - dflt["lookback_years"]), 1, 1)
    fails, unverified, warns, info, soon, ok_rows, calendar_rows = [], [], [], [], [], [], []
    seen = {}
    live = 0
    for i, r in enumerate(rows, start=2):
        item, auth, owner = get(r, "item"), get(r, "authority"), get(r, "owner")
        status = get(r, "status").lower()
        tag = f"row {i} '{item or '(no item)'}'" + (f" ({auth})" if auth else "")
        if status in SKIP:
            info.append(f"{tag}: status '{status}', skipped")
            continue
        live += 1
        bad, nv = [], []
        if not item:
            bad.append("no item name")
        if not auth:
            warns.append(f"{tag}: no authority named")
        if not owner:
            bad.append("no owner")
        key = (item.lower(), auth.lower())
        if item and key in seen:
            warns.append(f"{tag}: same item and authority as row {seen[key]}")
        seen.setdefault(key, i)

        due_text, rule_text = get(r, "due_date"), get(r, "rule")
        kind = params = None
        try:
            if due_text and rule_text:
                warns.append(f"{tag}: has both a due date and a rule; the rule is used")
            text = rule_text or due_text
            if not text:
                bad.append("no due date and no rule")
            else:
                try:
                    d = parse_date(text)
                    kind, params = "once", {"date": d}
                except LookupError:
                    kind, params = parse_rule(text)
        except ValueError as exc:
            bad.append(str(exc))
        except LookupError as exc:
            nv.append(f"rule '{exc.args[0]}' is not one the script reads (see --help for the rule forms)")

        done_through = None
        try:
            done_through = parse_date(get(r, "done_through"))
        except ValueError as exc:
            bad.append(f"done_through: {exc}")
        except LookupError as exc:
            nv.append(f"done_through '{exc.args[0]}' is not a date YYYY-MM-DD")

        dates = []
        if kind:
            dates = [(d, shift(d, args.weekend)) for d in occurrences(kind, params, back, end)]
            recurring = kind != "once"
            past = [(d, s) for d, s in dates if s < as_of]
            if not recurring:
                if past and status not in DONE:
                    d, s = past[0]
                    bad.append(f"overdue: due {s}, {(as_of - s).days} days ago, status {status or 'not given'}")
            else:
                if status in DONE and not done_through:
                    warns.append(f"{tag}: status '{status}' on a recurring row says nothing about which date; use done_through")
                if done_through:
                    late = [(d, s) for d, s in past if d > done_through]
                    if late:
                        bad.append("overdue: " + ", ".join(f"due {s}" for d, s in late)
                                   + f" (done through {done_through})")
                elif past:
                    d, s = past[-1]
                    nv.append(f"no done_through, so the occurrence due {s} cannot be judged done or overdue")
            for d, s in dates:
                if as_of <= s <= end:
                    calendar_rows.append((s, item, auth, owner, d))
                    if (s - as_of).days <= within:
                        soon.append((s, f"DUE SOON {s} (in {(s - as_of).days} days) {tag} owner {owner or '(none)'}"))
            if kind == "yearly" and params["month"] == 2 and params["day"] == 29:
                info.append(f"{tag}: yearly 02-29 falls on 02-28 in years without 29 February")
            if args.weekend == "next" and any(d != s for d, s in dates):
                info.append(f"{tag}: weekend dates moved to Monday")
        for b in bad:
            fails.append(f"{tag}: {b}")
        for n in nv:
            unverified.append(f"{tag}: {n}")
        if not bad and not nv:
            ok_rows.append(tag)

    if args.out is not None and calendar_rows:
        calendar_rows.sort()
        try:
            if args.out.suffix.lower() == ".csv":
                with open(args.out, "x", newline="", encoding="utf-8") as fh:
                    w = csv.writer(fh)
                    w.writerow(["date", "item", "authority", "owner", "rule_date"])
                    for s, item, auth, owner, d in calendar_rows:
                        w.writerow([s.isoformat(), item, auth, owner, d.isoformat()])
            else:
                stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//mstack//company-calendar//EN"]
                for n, (s, item, auth, owner, d) in enumerate(calendar_rows):
                    esc = lambda t: t.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;")
                    lines += ["BEGIN:VEVENT", f"UID:company-calendar-{s:%Y%m%d}-{n}@mstack.invalid", f"DTSTAMP:{stamp}",
                              f"DTSTART;VALUE=DATE:{s:%Y%m%d}", f"SUMMARY:{esc(item)}" + (f" ({esc(auth)})" if auth else ""),
                              f"DESCRIPTION:owner {esc(owner or 'none')}", "END:VEVENT"]
                lines.append("END:VCALENDAR")
                with open(args.out, "x", newline="", encoding="utf-8") as fh:
                    fh.write("\r\n".join(lines) + "\r\n")
            print(f"wrote {len(calendar_rows)} dates to {args.out} (new file)")
        except FileExistsError:
            print(f"blocked: {args.out} exists; this script never overwrites a file, pick a new name")
            return 2

    print(f"rows fine: {len(ok_rows)} of {live} live rows; {len(calendar_rows)} dates from {as_of} to {end}")
    for x in ok_rows:
        print(f"  ok   {x}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for _, x in sorted(soon):
        print(x)
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: the dates come from your CSV only; whether a deadline is the legally right one is not checked."
          " Not legal or tax advice.")
    if live == 0:
        print("RESULT pass: nothing to check; every row is marked dropped or not applicable")
        return 0
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else "")
              + f"; {len(soon)} due within {within} days")
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} row(s) could not be judged; those rows are not a pass")
        return 2
    print(f"RESULT pass: {live} items, none overdue, every item has an owner; {len(soon)} due within {within} days")
    return 0


if __name__ == "__main__":
    sys.exit(main())
