#!/usr/bin/env python3
"""Check a records inventory CSV against a records retention schedule (JSON). Read-only.

  retention_check.py inventory.csv --schedule schedule.json
  retention_check.py inventory.csv --schedule schedule.json --as-of 2026-12-10 --soon 90
  retention_check.py inventory.csv --schedule schedule.json --out review.csv
  retention_check.py inventory.csv --schedule schedule.json --map record_type="Series" --map hold="On hold"

What it checks, per record (one row of the inventory):
  type        the record type is a series in the schedule; a type the schedule does not list is a FAIL
              (the record has no retention rule)
  due         trigger date (created or last action, as the series says) + retention period, after the
              cutoff if the series has one, is on or before --as-of and the record is not on legal hold:
              a FAIL, listed for review with the disposition the schedule names
  hold        a record on legal hold has a hold reason; a hold with no reason is a FAIL. A record past its
              period but on hold is listed for information only (the hold keeps it)
  dates       the date the trigger needs is present and readable; otherwise the record is NOT VERIFIED
Records due within --soon days are listed for information. Permanent series are never due.
Duplicate record ids and a last action before the creation date are warnings.

Schedule file (JSON):
  {"name": "Example schedule", "version": "2026-1",
   "series": {"FIN-01": {"title": "Invoices", "retention": "7y", "trigger": "created",
                         "cutoff": "calendar_year", "disposition": "destroy"},
              "HR-02": {"retention": "permanent", "disposition": "transfer to archive"}}}
  retention: "7y", "18m", "30d" or a number of years, or "permanent".
  trigger:   "created" (default) or "last_action".
  cutoff:    "none" (default), "calendar_year" (the period starts on 1 January after the trigger date) or
             "fiscal_year" (starts at the next "fiscal_year_start", MM-DD, set at the top of the file).
The schedule's name and version are printed; the check is only as right as the schedule given.
This is date arithmetic against the user's schedule. It is not legal advice; a records manager signs off.

Inventory columns are found by common names; --map canonical=header (repeatable) names one the script missed.
Canonical names: record_id record_type created last_action hold hold_reason title.
Dates are YYYY-MM-DD unless --date-format is given. Hold values are read with the words in
references/hold-values.json (yes/no, true/false, y/n, 1/0; empty means no hold).

--out writes the records due for review to a NEW CSV; it refuses to overwrite an existing file.

Exit codes: 0 = pass, 1 = fail (records due and not on hold, unknown types, holds without a reason),
            2 = not verified (a date the trigger needs is missing or unreadable, a hold value it cannot read,
                a series with no usable retention) or blocked (no inventory, no schedule, columns it cannot
                map, an --out file that exists). The last line printed is the result.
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
HOLD_FILE = HERE.parent / "references" / "hold-values.json"

ALIASES = {
    "record_id": ["record_id", "id", "record", "record_no", "record_number", "ref", "reference", "file_id", "item_id"],
    "record_type": ["record_type", "type", "series", "series_code", "schedule_code", "category", "record_series",
                    "class", "classification"],
    "created": ["created", "created_date", "created_on", "date_created", "creation_date", "opened", "date_opened"],
    "last_action": ["last_action", "last_action_date", "last_activity", "closed", "closed_date", "date_closed",
                    "last_modified", "modified", "last_used"],
    "hold": ["legal_hold", "hold", "on_hold", "litigation_hold", "lit_hold", "hold_flag"],
    "hold_reason": ["hold_reason", "reason", "legal_hold_reason", "hold_ref", "hold_matter", "matter"],
    "title": ["title", "name", "description", "subject"],
}
DEFAULT_TRUE = ["yes", "y", "true", "t", "1", "on hold", "hold", "x"]
DEFAULT_FALSE = ["no", "n", "false", "f", "0", "none", "-", ""]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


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


def add_months(d, months):
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return datetime.date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def parse_period(value):
    """Return ('permanent', None) or (unit, amount) with unit in y/m/d. ValueError if unusable."""
    if isinstance(value, bool) or value is None:
        raise ValueError(value)
    if isinstance(value, (int, float)):
        if value < 0 or int(value) != value:
            raise ValueError(value)
        return "y", int(value)
    s = str(value).strip().lower()
    if s in ("permanent", "perm", "forever", "indefinite"):
        return "permanent", None
    m = re.fullmatch(r"(\d+)\s*(y|yr|yrs|year|years|m|mo|month|months|d|day|days)?", s)
    if not m:
        raise ValueError(value)
    unit = (m.group(2) or "y")[0]
    return unit, int(m.group(1))


def add_period(d, unit, amount):
    if unit == "y":
        return add_months(d, 12 * amount)
    if unit == "m":
        return add_months(d, amount)
    return d + datetime.timedelta(days=amount)


def cutoff_start(d, cutoff, fy_start):
    if cutoff in (None, "", "none"):
        return d
    if cutoff == "calendar_year":
        return datetime.date(d.year + 1, 1, 1)
    if cutoff == "fiscal_year":
        month, day = fy_start
        start = datetime.date(d.year, month, day)
        return start if start > d else datetime.date(d.year + 1, month, day)
    raise ValueError(cutoff)


def load_hold_words():
    try:
        data = json.loads(HOLD_FILE.read_text(encoding="utf-8"))
        return ([w.lower() for w in data["true_words"]["value"]], [w.lower() for w in data["false_words"]["value"]],
                int(data.get("soon_days", {}).get("value", 90)))
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return DEFAULT_TRUE, DEFAULT_FALSE, 90


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("inventory", help="CSV with one row per record")
    p.add_argument("--schedule", help="retention schedule JSON (see above)")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--as-of", help="date the check is made for (default today), YYYY-MM-DD")
    p.add_argument("--soon", type=int, help="list records due within this many days (default from references/hold-values.json, 90)")
    p.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the dates (default %%Y-%%m-%%d)")
    p.add_argument("--out", help="write the records due for review to this NEW CSV (refuses to overwrite)")
    args = p.parse_args()

    inv_path = pathlib.Path(args.inventory)
    if not inv_path.is_file():
        print(f"blocked: inventory {inv_path} does not exist or is not a file")
        return 2
    if not args.schedule:
        print("blocked: no retention schedule given; pass --schedule <file.json> with the approved schedule")
        return 2
    sch_path = pathlib.Path(args.schedule)
    if not sch_path.is_file():
        print(f"blocked: schedule {sch_path} does not exist")
        return 2
    out_path = pathlib.Path(args.out) if args.out else None
    if out_path and out_path.exists():
        print(f"blocked: {out_path} exists; give a new file name for --out (nothing is overwritten)")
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
        as_of = datetime.date.fromisoformat(args.as_of) if args.as_of else datetime.date.today()
    except ValueError:
        print(f"blocked: --as-of {args.as_of!r} is not YYYY-MM-DD")
        return 2

    # --- schedule ---
    try:
        sched = json.loads(sch_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"blocked: cannot read the schedule {sch_path}: {exc}")
        return 2
    series_raw = sched.get("series") if isinstance(sched, dict) else None
    if not isinstance(series_raw, dict) or not series_raw:
        print("blocked: the schedule has no \"series\" object of record types; see --help for the format")
        return 2
    fy_start = (7, 1)
    if sched.get("fiscal_year_start"):
        try:
            mm, dd = (int(x) for x in str(sched["fiscal_year_start"]).split("-"))
            datetime.date(2001, mm, dd)
            fy_start = (mm, dd)
        except ValueError:
            print(f"blocked: fiscal_year_start {sched['fiscal_year_start']!r} is not MM-DD")
            return 2
    warns, info, fails, unverified = [], [], [], []
    series, bad_series = {}, {}
    for code, entry in series_raw.items():
        key = str(code).strip().upper()
        if not isinstance(entry, dict):
            entry = {"retention": entry}
        try:
            unit, amount = parse_period(entry.get("retention", entry.get("retention_years")))
        except ValueError:
            bad_series[key] = f"retention {entry.get('retention')!r} is not a period like 7y, 18m, 30d or permanent"
            continue
        trigger = str(entry.get("trigger", "created")).strip().lower()
        if trigger not in ("created", "last_action"):
            bad_series[key] = f"trigger {trigger!r} is not created or last_action"
            continue
        cutoff = str(entry.get("cutoff", "none")).strip().lower()
        if cutoff not in ("none", "calendar_year", "fiscal_year"):
            bad_series[key] = f"cutoff {cutoff!r} is not none, calendar_year or fiscal_year"
            continue
        series[key] = dict(unit=unit, amount=amount, trigger=trigger, cutoff=cutoff,
                           disposition=str(entry.get("disposition", "review")).strip() or "review",
                           title=str(entry.get("title", "")).strip())
    name, version = sched.get("name"), sched.get("version")

    # --- inventory ---
    try:
        with open(inv_path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {inv_path}: {exc}")
        return 2
    cols = map_headers(headers, mapping)
    need = [c for c in ("record_id", "record_type") if c not in cols]
    if not ("created" in cols or "last_action" in cols):
        need.append("created or last_action")
    if need:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no column found for {', '.join(need)}; name it with --map <canonical>=<header>")
        return 2
    if not rows:
        print(f"columns seen: {', '.join(headers)}")
        print(f"blocked: no records in {inv_path}")
        return 2

    true_words, false_words, soon_default = load_hold_words()
    if args.soon is None:
        args.soon = soon_default
    print(f"retention check: {len(rows)} records from {inv_path}, as of {as_of}")
    print(f"schedule: {name or '(no name)'} version {version or '(no version)'} from {sch_path}, "
          f"{len(series)} usable series")
    print("columns used: " + ", ".join(f"{c}={cols[c]}" for c in ALIASES if c in cols))
    if not name or not version:
        warns.append("the schedule file has no name or version; the report cannot say which schedule it used")
    if "hold" not in cols:
        warns.append("no legal hold column: every record is treated as not on hold")
    for key, why in sorted(bad_series.items()):
        warns.append(f"series {key} in the schedule is unusable: {why}")

    get = lambda row, c: (row.get(cols[c]) or "").strip() if c in cols else ""

    def date_of(row, c):
        text = get(row, c)
        if not text:
            return None
        return datetime.datetime.strptime(text[:10] if args.date_format == "%Y-%m-%d" else text, args.date_format).date()

    due_rows, seen_ids, clean = [], {}, 0
    counts = {"due": 0, "held": 0, "permanent": 0, "kept": 0}
    for i, row in enumerate(rows, 2):
        rid = get(row, "record_id") or f"(row {i})"
        where = f"{rid} (row {i})"
        seen_ids.setdefault(rid, []).append(i)
        rtype = get(row, "record_type").upper()
        bad, nv = [], []

        hold_text = get(row, "hold").lower()
        if hold_text in true_words:
            on_hold = True
        elif hold_text in false_words:
            on_hold = False
        else:
            on_hold = None
            nv.append(f"legal hold value {get(row, 'hold')!r} is not a yes or no")
        reason = get(row, "hold_reason")
        if on_hold and not reason:
            bad.append("on legal hold with no hold reason")

        if not rtype:
            bad.append("no record type, so no retention rule applies")
        elif rtype in bad_series:
            nv.append(f"type {rtype} has an unusable schedule entry ({bad_series[rtype]})")
        elif rtype not in series:
            bad.append(f"type {rtype} is not in the schedule, so no retention rule applies")
        else:
            s = series[rtype]
            if s["unit"] == "permanent":
                counts["permanent"] += 1
            else:
                try:
                    created = date_of(row, "created")
                except ValueError:
                    created = "?"
                    if s["trigger"] == "created":
                        nv.append(f"unreadable created date {get(row, 'created')!r}")
                try:
                    last = date_of(row, "last_action")
                except ValueError:
                    last = "?"
                    if s["trigger"] == "last_action":
                        nv.append(f"unreadable last action date {get(row, 'last_action')!r}")
                if isinstance(created, datetime.date) and isinstance(last, datetime.date) and last < created:
                    warns.append(f"{where}: last action {last} is before the created date {created}")
                trig = created if s["trigger"] == "created" else last
                if trig is None:
                    nv.append(f"no {s['trigger'].replace('_', ' ')} date, which type {rtype} counts from")
                elif isinstance(trig, datetime.date):
                    start = cutoff_start(trig, s["cutoff"], fy_start)
                    end = add_period(start, s["unit"], s["amount"])
                    period = f"{s['amount']}{s['unit']}"
                    basis = f"{s['trigger'].replace('_', ' ')} {trig}" + (f", cutoff {start}" if start != trig else "")
                    if end <= as_of:
                        if on_hold:
                            counts["held"] += 1
                            info.append(f"{where}: retention of {period} ended {end} ({basis}) but it is on legal "
                                        f"hold ({reason or 'no reason given'}); kept")
                        elif on_hold is False:
                            counts["due"] += 1
                            bad.append(f"past retention: type {rtype} keeps {period} from {basis}, ended {end}; "
                                       f"not on hold; review for disposition: {s['disposition']}")
                            due_rows.append(dict(record_id=rid, row=i, record_type=rtype, trigger=s["trigger"],
                                                 trigger_date=str(trig), retention=period, retention_ended=str(end),
                                                 disposition=s["disposition"], title=get(row, "title")))
                        else:
                            nv.append(f"retention ended {end} but the hold value cannot be read, so it is not "
                                      f"listed as due")
                    else:
                        counts["kept"] += 1
                        if (end - as_of).days <= args.soon:
                            info.append(f"{where}: type {rtype} retention ends {end}, within {args.soon} days")
        for b in bad:
            fails.append(f"{where}: {b}")
        for n in nv:
            unverified.append(f"{where}: {n}")
        if not bad and not nv:
            clean += 1

    for rid, at in seen_ids.items():
        if len(at) > 1:
            warns.append(f"record id {rid} appears {len(at)} times (rows {', '.join(map(str, at))})")

    print(f"checked and fine: {clean} of {len(rows)} records "
          f"(within retention {counts['kept']}, permanent {counts['permanent']}, past retention but held "
          f"{counts['held']}, due for review {counts['due']})")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    if out_path and due_rows:
        try:
            with open(out_path, "x", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(due_rows[0]))
                w.writeheader()
                w.writerows(due_rows)
            print(f"wrote {len(due_rows)} record(s) due for review to {out_path} (new file)")
        except FileExistsError:
            print(f"blocked: {out_path} appeared while running; nothing written")
            return 2
    elif out_path:
        print(f"no records due for review; {out_path} not written")
    print("note: checked against the schedule file given only; nothing was deleted or changed. "
          "Not legal advice; a records manager signs off before any disposal")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s), {counts['due']} record(s) due for review"
              + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} record(s) could not be checked; they are not a pass")
        return 2
    print(f"RESULT pass: {len(rows)} records within the schedule, no record due, every hold has a reason")
    return 0


if __name__ == "__main__":
    sys.exit(main())
