#!/usr/bin/env python3
"""Check a sales pipeline export: open deals missing a stage, amount, close date or next step, slipped close
dates, overdue next steps and stale deals, then a weighted forecast per close month and per owner. Read-only.

  pipeline_check.py deals.csv                              stages and stale days from references/stages.json
  pipeline_check.py deals.csv --stages our-stages.json     your own stage list and win probabilities
  pipeline_check.py deals.csv --as-of 2026-12-10 --stale-days 21 --quota 300000
  pipeline_check.py deals.csv --map stage="Deal Stage" --map amount="Deal Value" --currency USD
  pipeline_check.py deals.csv --json NEW_FILE
  pipeline_check.py deals.csv --date-format %d/%m/%Y          when day/month order is ambiguous

Input: a CSV exported from any CRM, one row per deal. Columns are found by name; --map KEY=HEADER renames.
Keys: deal, owner, stage, amount, currency, close_date, next_step, next_step_date, last_activity, created.
Required: stage, amount, close_date. Without next_step, next_step_date or last_activity columns those checks
do not run and the result says so.

Stages: --stages FILE is either the format of references/stages.json or a plain {"Stage": probability}
object (probability 0 to 1, or 0 to 100). A stage whose name contains "won" or "lost" (or has status won or
lost) is closed and left out of the checks and the forecast. A stage that is not in the list is not verified
for that deal and is left out of the weighted forecast.

Checks on every open deal (as of --as-of, default today):
  missing stage, amount, close date, next step or next step date      fail
  amount zero or below                                                fail
  close date before as-of (slipped)                                   fail
  next step date before as-of (overdue)                               fail
  no activity for more than --stale-days days (stale)                 fail
  unreadable amount or date, unknown stage                            not verified for that deal

Forecast: raw and weighted (amount x probability) per close month and per owner, totals, and with --quota
the coverage ratio (pipeline / quota). Deals whose close date has passed are grouped as "past due".
Deals in more than one currency are not added up: pass --currency to total one currency (the others are
listed and left out), or convert them first.

End states (the last line printed):
  RESULT pass               every open deal is complete, current and active
  RESULT fail: ...          at least one open deal fails a check above
  RESULT not verified: ...  no deal fails, but some could not be checked or a check could not run
  blocked: ...              no file, an .xlsx file, a required column missing, mixed currencies without
                            --currency, a bad --stages file, or the --json file exists
Exit codes: 0 pass, 1 fail, 2 not verified or blocked.

This is arithmetic on the user's own export. Probabilities are the user's (or the example defaults), not a
prediction of what will close.
"""
import argparse
import collections
import csv
import datetime
import decimal
import json
import os
import pathlib
import re
import sys

D = decimal.Decimal
REFERENCES = pathlib.Path(__file__).resolve().parent.parent / "references" / "stages.json"

NAMES = {
    "deal": ["deal", "deal name", "name", "opportunity", "opportunity name", "title", "account", "company"],
    "owner": ["owner", "deal owner", "rep", "sales rep", "account executive", "ae", "assigned to", "opportunity owner"],
    "stage": ["stage", "deal stage", "pipeline stage", "status", "sales stage"],
    "amount": ["amount", "deal amount", "value", "deal value", "arr", "acv", "total", "expected revenue"],
    "currency": ["currency", "deal currency", "currency code"],
    "close_date": ["close date", "expected close date", "close", "closing date", "close_date", "expected close"],
    "next_step": ["next step", "next steps", "next action", "next_step"],
    "next_step_date": ["next step date", "next step due", "next action date", "next_step_date", "next step due date"],
    "last_activity": ["last activity", "last activity date", "last contacted", "last touch", "last_activity",
                      "last activity at", "last modified activity"],
    "created": ["created", "create date", "created date", "created at", "created_date"],
}
REQUIRED = ["stage", "amount", "close_date"]
DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d-%b-%Y",
                "%b %d %Y", "%b %d, %Y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ"]
DATE_KEYS = ["close_date", "next_step_date", "last_activity", "created"]


def blocked(text):
    print(f"blocked: {text}")
    return 2


def money(value):
    sign = "-" if value < 0 else ""
    return f"{sign}{abs(value):,.2f}"


def parse_amount(text):
    """Decimal, None for an empty cell, or raise ValueError."""
    raw = (text or "").strip()
    if not raw:
        return None
    neg = raw.startswith("(") and raw.endswith(")")
    if neg:
        raw = raw[1:-1].strip()
    raw = re.sub(r"^[A-Z]{3}\s*|\s*[A-Z]{3}$", "", raw)
    if re.search(r"[A-Za-z]", raw):
        raise ValueError("text in the amount")
    raw = re.sub(r"[^\d.,+\-]", "", raw)
    if raw.count(",") and raw.count("."):
        raw = raw.replace(",", "")
    elif raw.count(",") == 1 and len(raw.split(",")[1]) == 2 and "." not in raw:
        raw = raw.replace(",", ".")
    else:
        raw = raw.replace(",", "")
    if raw in ("", "+", "-", "."):
        raise ValueError("no number")
    try:
        value = D(raw)
    except decimal.InvalidOperation as exc:
        raise ValueError("not a number") from exc
    return -value if neg else value


def pick_date_format(values):
    """Return (format, ambiguous): the format that reads the most values; ambiguous when another format
    reads just as many (for example 12/08/2026 as day/month or month/day)."""
    counts = []
    for fmt in DATE_FORMATS:
        n = 0
        for v in values:
            try:
                datetime.datetime.strptime(v.strip(), fmt)
                n += 1
            except ValueError:
                pass
        counts.append((n, fmt))
    best_n = max(n for n, _ in counts)
    tied = [fmt for n, fmt in counts if n == best_n]
    return tied[0], best_n > 0 and len(tied) > 1


def parse_date(text, fmt):
    raw = (text or "").strip()
    if not raw:
        return None
    return datetime.datetime.strptime(raw, fmt).date()


def norm(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def load_stages(path):
    """Return ({normalised name: (display name, probability, status)}, stale_days or None, source label)."""
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    stale = None
    if isinstance(data, dict) and "stages" in data:
        block = data["stages"]
        items = block["value"] if isinstance(block, dict) and "value" in block else block
        sd = data.get("stale_days")
        if isinstance(sd, dict) and "value" in sd:
            stale = int(sd["value"])
        elif isinstance(sd, (int, float)):
            stale = int(sd)
    elif isinstance(data, dict):
        items = [{"name": k, "probability": v} for k, v in data.items() if not k.startswith("_")]
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError("expected an object or a list of stages")
    stages = {}
    for item in items:
        if not isinstance(item, dict) or "name" not in item or "probability" not in item:
            raise ValueError(f"each stage needs a name and a probability: {item!r}")
        p = D(str(item["probability"]))
        if p > 1:
            p = p / 100
        if p < 0 or p > 1:
            raise ValueError(f"probability of '{item['name']}' is outside 0 to 1 (or 0 to 100)")
        status = str(item.get("status", "")).lower()
        name_l = norm(item["name"])
        if not status:
            status = "won" if re.search(r"\bwon\b", name_l) else "lost" if re.search(r"\blost\b", name_l) else "open"
        stages[name_l] = (str(item["name"]), p, status)
    if not stages:
        raise ValueError("no stages in the file")
    return stages, stale


def closed_by_name(stage_text):
    s = norm(stage_text)
    if re.search(r"\bwon\b", s):
        return "won"
    if re.search(r"\blost\b", s) or s in ("closed - lost", "dead", "disqualified"):
        return "lost"
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", help="deals CSV exported from the CRM")
    parser.add_argument("--stages", help="JSON file with your stage list and win probabilities")
    parser.add_argument("--as-of", help="the date to check against (YYYY-MM-DD); default: today")
    parser.add_argument("--stale-days", type=int, help="days without activity before an open deal is stale")
    parser.add_argument("--quota", help="quota for the forecast period; prints pipeline coverage")
    parser.add_argument("--currency", help="total only deals in this currency when the export mixes currencies")
    parser.add_argument("--map", action="append", default=[], metavar="KEY=HEADER",
                        help="use HEADER for KEY (deal, owner, stage, amount, currency, close_date, next_step, "
                             "next_step_date, last_activity, created); repeatable")
    parser.add_argument("--date-format", help="strptime format of the dates, e.g. %%d/%%m/%%Y; default: detected")
    parser.add_argument("--json", help="also write the result to this NEW file (refuses to overwrite)")
    args = parser.parse_args()

    path = pathlib.Path(args.file)
    if not path.exists():
        return blocked(f"{path} does not exist")
    if path.suffix.lower() in (".xlsx", ".xls", ".numbers"):
        return blocked(f"{path.name} is a spreadsheet; export the deals sheet to CSV first "
                       "(or run sheet-audit first if it is installed)")
    if args.json and os.path.exists(args.json):
        return blocked(f"--json file {args.json} exists; give a new file name")

    stages_path = args.stages or REFERENCES
    try:
        stages, ref_stale = load_stages(stages_path)
    except (OSError, ValueError, json.JSONDecodeError, decimal.InvalidOperation) as exc:
        return blocked(f"cannot read the stages file {stages_path}: {exc}")
    example_stages = not args.stages
    stale_days = args.stale_days if args.stale_days is not None else ref_stale
    if stale_days is None:
        stale_days = load_stages(REFERENCES)[1]

    if args.as_of:
        try:
            as_of = datetime.date.fromisoformat(args.as_of)
        except ValueError:
            return blocked(f"--as-of '{args.as_of}' is not YYYY-MM-DD")
    else:
        as_of = datetime.date.today()

    quota = None
    if args.quota:
        try:
            quota = parse_amount(args.quota)
        except ValueError:
            quota = None
        if not quota or quota <= 0:
            return blocked(f"--quota '{args.quota}' is not a positive number")

    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return blocked(f"cannot read {path.name} as CSV: {exc}")
    if not headers:
        return blocked(f"{path.name} has no header row")

    lowered = {h.strip().lower(): h for h in headers if h}
    cols = {}
    for item in args.map:
        if "=" not in item:
            return blocked(f"--map '{item}' is not KEY=HEADER")
        key, header = (s.strip() for s in item.split("=", 1))
        if key not in NAMES:
            return blocked(f"--map key '{key}' is not one of: {', '.join(NAMES)}")
        if header.lower() not in lowered:
            return blocked(f"--map {key}: '{header}' is not a column; columns are: {', '.join(headers)}")
        cols[key] = lowered[header.lower()]
    for key, names in NAMES.items():
        if key in cols:
            continue
        for name in names:
            if name in lowered and lowered[name] not in cols.values():
                cols[key] = lowered[name]
                break
    missing = [k for k in REQUIRED if k not in cols]
    if missing:
        return blocked(f"no {', '.join(missing)} column found; columns are: {', '.join(headers)}. "
                       f"Map them with --map, for example --map {missing[0]}=\"<header>\"")
    if not rows:
        return blocked(f"{path.name} has a header but no deals")

    print(f"pipeline check: {path.name}, {len(rows)} deal row(s), as of {as_of}")
    print("columns: " + ", ".join(f"{k}={cols[k]!r}" for k in NAMES if k in cols))
    src = "references/stages.json (an EXAMPLE stage list, verified false)" if example_stages else str(stages_path)
    print(f"stages from {src}: " + ", ".join(f"{v[0]} {v[1] * 100:.0f}%" for v in stages.values()))
    print(f"stale after {stale_days} day(s) without activity")

    # One date format for every date column: CRM exports use one format, and pooling the columns settles
    # day/month order when one column alone is ambiguous.
    date_values = [r.get(cols[k]) or "" for k in DATE_KEYS if k in cols for r in rows if (r.get(cols[k]) or "").strip()]
    if args.date_format:
        date_fmt = args.date_format
    else:
        date_fmt, ambiguous = pick_date_format(date_values)
        if ambiguous:
            print(f"WARN date format is ambiguous (day/month order); read as {date_fmt}. Pass --date-format to set it")
    fmts = {k: date_fmt for k in DATE_KEYS if k in cols}

    not_run = []
    for key, label in (("next_step", "next step"), ("next_step_date", "next step date"),
                       ("last_activity", "stale (last activity)")):
        if key not in cols:
            not_run.append(f"no {key} column: the {label} check did not run")

    fails, unverified, open_deals, closed = [], [], [], collections.Counter()
    seen_names = collections.Counter()
    for line_no, row in enumerate(rows, start=2):
        name = (row.get(cols["deal"]) or "").strip() if "deal" in cols else ""
        label = f"{name} (line {line_no})" if name else f"line {line_no}"
        if name:
            seen_names[name] += 1
        stage_text = (row.get(cols["stage"]) or "").strip()
        stage = stages.get(norm(stage_text))
        status = stage[2] if stage else closed_by_name(stage_text)
        if status in ("won", "lost"):
            closed[status] += 1
            continue
        problems, unknown = [], []
        deal = {"label": label, "deal": name, "line": line_no,
                "owner": (row.get(cols["owner"]) or "").strip() if "owner" in cols else "",
                "currency": (row.get(cols["currency"]) or "").strip().upper() if "currency" in cols else "",
                "stage": stage_text, "probability": stage[1] if stage else None}
        if not stage_text:
            problems.append("no stage")
        elif not stage:
            unknown.append(f"stage '{stage_text}' is not in the stage list")
        try:
            amount = parse_amount(row.get(cols["amount"]))
        except ValueError:
            amount = "bad"
            unknown.append(f"amount '{row.get(cols['amount'])}' cannot be read")
        if amount is None:
            problems.append("no amount")
        elif amount != "bad" and amount <= 0:
            problems.append(f"amount {money(amount)} is zero or below")
        deal["amount"] = amount if isinstance(amount, D) else None
        dates = {}
        for key in DATE_KEYS:
            if key not in cols:
                continue
            raw = row.get(cols[key]) or ""
            try:
                dates[key] = parse_date(raw, fmts[key])
            except ValueError:
                dates[key] = "bad"
                unknown.append(f"{key.replace('_', ' ')} '{raw.strip()}' cannot be read")
        close = dates.get("close_date")
        if close is None:
            problems.append("no close date")
        elif close != "bad" and close < as_of:
            problems.append(f"close date {close} has passed (slipped {(as_of - close).days} day(s))")
        deal["close"] = close if isinstance(close, datetime.date) else None
        if "next_step" in cols and not (row.get(cols["next_step"]) or "").strip():
            problems.append("no next step")
        if "next_step_date" in cols:
            nsd = dates.get("next_step_date")
            if nsd is None:
                problems.append("no next step date")
            elif nsd != "bad" and nsd < as_of:
                problems.append(f"next step date {nsd} is overdue")
        if "last_activity" in cols:
            last = dates.get("last_activity")
            created = dates.get("created")
            ref = last if isinstance(last, datetime.date) else created if isinstance(created, datetime.date) else None
            if last is None and ref is None:
                problems.append("no activity date")
            elif ref is not None and (as_of - ref).days > stale_days:
                what = "last activity" if ref is last else "created (no activity logged)"
                problems.append(f"stale: {what} {ref}, {(as_of - ref).days} day(s) ago")
        if problems:
            fails.append((label, problems))
        if unknown:
            unverified.append((label, unknown))
        open_deals.append(deal)

    print(f"open deals: {len(open_deals)}; closed won {closed['won']}, closed lost {closed['lost']} (not checked)")
    for name, n in seen_names.items():
        if n > 1:
            print(f"WARN deal name '{name}' appears {n} times; check for duplicates")

    # Currency
    currencies = sorted({d["currency"] for d in open_deals if d["currency"]})
    left_out = []
    total_currency = currencies[0] if len(currencies) == 1 else ""
    if len(currencies) > 1:
        if not args.currency:
            for label, problems in fails:
                print(f"FAIL {label}: " + "; ".join(problems))
            return blocked(f"open deals are in {len(currencies)} currencies ({', '.join(currencies)}); "
                           "totals would mix them. Pass --currency to total one, or convert the amounts first")
        total_currency = args.currency.upper()
        left_out = [d for d in open_deals if d["currency"] and d["currency"] != total_currency]
        if left_out:
            unverified.append((f"{len(left_out)} deal(s) in other currencies",
                               [f"left out of totals: " + ", ".join(f"{d['label']} {d['currency']}" for d in left_out)]))
    elif args.currency and currencies and currencies[0] != args.currency.upper():
        unverified.append(("currency", [f"--currency {args.currency.upper()} but every deal is in {currencies[0]}"]))
        left_out = list(open_deals)
        total_currency = args.currency.upper()

    counted = [d for d in open_deals if d not in left_out and d["amount"] is not None and d["amount"] > 0]
    by_month = collections.OrderedDict()
    by_owner = collections.OrderedDict()
    raw_total = weighted_total = D(0)
    unweighted_unknown = D(0)
    for d in sorted(counted, key=lambda x: (x["close"] or datetime.date.max, x["line"])):
        if d["close"] is None:
            month = "no close date"
        elif d["close"] < as_of:
            month = "past due"
        else:
            month = f"{d['close'].year:04d}-{d['close'].month:02d}"
        owner = d["owner"] or "(no owner)"
        raw_total += d["amount"]
        w = d["amount"] * d["probability"] if d["probability"] is not None else None
        if w is None:
            unweighted_unknown += d["amount"]
        else:
            weighted_total += w
        for table, key in ((by_month, month), (by_owner, owner)):
            entry = table.setdefault(key, [0, D(0), D(0)])
            entry[0] += 1
            entry[1] += d["amount"]
            entry[2] += w if w is not None else D(0)

    cur = f" {total_currency}" if total_currency else ""
    print(f"\nforecast{cur} (weighted = amount x stage probability):")
    order = sorted(by_month, key=lambda k: ("0" if k == "past due" else "2" if k == "no close date" else "1") + k)
    for key in order:
        n, raw, w = by_month[key]
        print(f"  {key:<14} {n:>3} deal(s)  pipeline {money(raw):>14}  weighted {money(w.quantize(D('0.01'))):>14}")
    print("by owner:")
    for key, (n, raw, w) in by_owner.items():
        print(f"  {key:<20} {n:>3} deal(s)  pipeline {money(raw):>14}  weighted {money(w.quantize(D('0.01'))):>14}")
    weighted_q = weighted_total.quantize(D("0.01"))
    print(f"TOTAL pipeline{cur} {money(raw_total)}; weighted {money(weighted_q)}")
    if unweighted_unknown:
        print(f"  {money(unweighted_unknown)} of that pipeline has an unknown stage and is not weighted")
    if quota:
        cov = (raw_total / quota).quantize(D("0.01"))
        wcov = (weighted_total / quota).quantize(D("0.01"))
        print(f"coverage vs quota {money(quota)}: pipeline {cov}x, weighted {wcov}x")
    if example_stages:
        print("note: probabilities are the EXAMPLE defaults in references/stages.json; give your own with --stages")

    print()
    for label, problems in fails:
        print(f"FAIL {label}: " + "; ".join(problems))
    for label, items in unverified:
        print(f"NOT VERIFIED {label}: " + "; ".join(items))
    for item in not_run:
        print(f"NOT RUN {item}")

    if args.json:
        out = {"file": str(path), "as_of": str(as_of), "open_deals": len(open_deals), "closed": dict(closed),
               "currency": total_currency or None, "pipeline": str(raw_total), "weighted": str(weighted_q),
               "by_month": {k: {"deals": v[0], "pipeline": str(v[1]), "weighted": str(v[2].quantize(D('0.01')))}
                            for k, v in by_month.items()},
               "by_owner": {k: {"deals": v[0], "pipeline": str(v[1]), "weighted": str(v[2].quantize(D('0.01')))}
                            for k, v in by_owner.items()},
               "fail": [{"deal": l, "problems": p} for l, p in fails],
               "not_verified": [{"deal": l, "items": i} for l, i in unverified], "not_run": not_run,
               "stages_source": "example" if example_stages else str(stages_path), "stale_days": stale_days}
        if quota:
            out["quota"] = str(quota)
        with open(args.json, "x", encoding="utf-8") as fh:
            json.dump(out, fh, indent=2)
        print(f"wrote {args.json}")

    if fails:
        print(f"RESULT fail: {len(fails)} of {len(open_deals)} open deal(s) fail a check "
              f"(missing fields, slipped close dates, overdue next steps or stale)")
        return 1
    if not open_deals:
        print("RESULT pass: no open deals to check (nothing to do)")
        return 0
    if unverified or not_run:
        reasons = [f"{len(unverified)} item(s) could not be checked"] if unverified else []
        reasons += [f"{len(not_run)} check(s) did not run (missing columns)"] if not_run else []
        print("RESULT not verified: " + "; ".join(reasons))
        return 2
    print(f"RESULT pass: {len(open_deals)} open deal(s) complete, current and active")
    return 0


if __name__ == "__main__":
    sys.exit(main())
