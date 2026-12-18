#!/usr/bin/env python3
"""Reconcile call detail records (CDRs) against billed usage, per account and period. Read-only.

  cdr_reconcile.py cdrs.csv billed.csv                         record-level match by record id
  cdr_reconcile.py cdrs.csv billed.csv --rules rules.json      also re-rate every record with your rules
  cdr_reconcile.py cdrs.csv summary.csv --totals-only          billed file has one row per account and period
  cdr_reconcile.py cdrs.csv billed.csv --out findings.csv      also write the findings to a NEW csv
  cdr_reconcile.py cdrs.csv billed.csv --map record_id="Call Ref" --map quantity="Billed Min"

Two shapes of billed file:
  itemised  one billed line per record, with a record id column. Every CDR is matched to its billed line(s).
  summary   one row per account and period (and optionally type), no record id. Counts, quantities and amounts
            are compared per group. Record-level findings cannot be made; without --totals-only the run ends
            as not verified for that reason.

What it checks (itemised):
  unbilled        a chargeable CDR with no billed line                                   FAIL
  double-billed   a record id billed more than once                                      FAIL
  no CDR          a billed line whose record id is not in the CDR file                   FAIL
  wrong account   billed to another account than the CDR's                               FAIL
  wrong period    billed in another period than the CDR's start time falls in            FAIL
  mis-rated       billed quantity or amount differs from the rated value                 FAIL
                  (rated value = your --rules applied to the CDR, else the CDR's own rated amount column)
  duplicate CDR   the same record id twice in the CDR file                               NOT VERIFIED
  no rule         no rule for the type and no rated amount on the CDR                    NOT VERIFIED
CDRs whose period is not in the billed file are listed for information and not reconciled (they may not be
billed yet). Choose the periods with --period YYYY-MM (repeatable).

Rounding rules (JSON, see references/rating-rules.json): one rule per usage type, or per "plan/type":
  {"rules": {"voice": {"value": {"first": 60, "increment": 60, "unit_size": 60, "price_per_unit": "0.10"}}}}
  raw measure: voice = seconds, data = bytes, anything else = 1 per record
  rated raw   = 0 if raw is 0 and charge_zero is false; else first if raw <= first;
                else first + increments rounded up
  quantity    = rated raw / unit_size     (minutes for voice when unit_size is 60, MB for data when 1048576)
  amount      = quantity x price_per_unit, rounded half up to --decimals
"increment": "60/30" is shorthand for first 60, increment 30. Prices are read as decimals, never floats.

Periods are calendar months (YYYY-MM) of the start time as written, or bill cycles from --cycle-day. No time
zone conversion is done. Columns are found by common names; --map canonical=header names one it missed.
CDR canonical names: record_id account start type duration bytes bytes_up bytes_down plan rated_amount
Billed canonical names: record_id account period type count quantity amount

Exit codes: 0 = pass, 1 = fail (any FAIL above), 2 = not verified (records it could not rate or match)
            or blocked (missing file, columns it cannot map, --out exists). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP

CDR_ALIASES = {
    "record_id": ["record_id", "cdr_id", "call_id", "event_id", "record", "id", "usage_id"],
    "account": ["account", "account_id", "account_number", "acct", "customer_id", "subscriber_id"],
    "start": ["start", "start_time", "started_at", "event_time", "call_start", "timestamp", "datetime", "date_time", "date"],
    "type": ["type", "usage_type", "service", "event_type", "record_type", "service_type"],
    "duration": ["duration", "duration_s", "duration_sec", "duration_seconds", "seconds", "call_duration"],
    "bytes": ["bytes", "data_bytes", "volume_bytes", "total_bytes", "octets"],
    "bytes_up": ["bytes_up", "uplink_bytes", "upload_bytes"],
    "bytes_down": ["bytes_down", "downlink_bytes", "download_bytes"],
    "plan": ["plan", "rate_plan", "tariff", "price_plan"],
    "rated_amount": ["rated_amount", "rated_charge", "rated", "charge", "cost"],
}
BILL_ALIASES = {
    "record_id": CDR_ALIASES["record_id"],
    "account": CDR_ALIASES["account"],
    "period": ["period", "bill_period", "billing_period", "bill_cycle", "cycle", "month", "invoice_period"],
    "type": CDR_ALIASES["type"],
    "count": ["count", "record_count", "calls", "events", "call_count", "records"],
    "quantity": ["quantity", "billed_quantity", "billed_units", "units", "billed_minutes", "minutes", "billed_mb", "mb"],
    "amount": ["amount", "billed_amount", "charge", "line_amount", "total", "billed"],
}
TYPES = {"voice": ["voice", "call", "calls", "moc", "mtc", "phone"], "sms": ["sms", "text", "message", "msg"],
         "data": ["data", "gprs", "internet", "mobile_data", "packet"]}
TYPE_OF = {alias: canon for canon, names in TYPES.items() for alias in names}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def dec(text):
    """Decimal from text; None if empty; ValueError if unreadable."""
    if text is None or str(text).strip() == "":
        return None
    s = re.sub(r"^[^\d\-\.]+", "", str(text).strip()).replace(",", "").replace(" ", "")
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(text)


def seconds(text):
    """Duration in seconds from 61, 61.0 or 00:01:01."""
    if text is None or str(text).strip() == "":
        return None
    s = str(text).strip()
    if ":" in s:
        parts = s.split(":")
        try:
            total = Decimal(0)
            for p in parts:
                total = total * 60 + Decimal(p)
            return total
        except InvalidOperation:
            raise ValueError(text)
    return dec(s)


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


def read(path, aliases, mapping):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = map_headers(headers, aliases, mapping)
    out = []
    for i, row in enumerate(rows, 2):
        if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
            continue
        rec = {c: (row.get(h) or "").strip() for c, h in cols.items()}
        rec["_row"] = i
        out.append(rec)
    return out, headers, cols


def period_of(dt, cycle_day):
    if cycle_day <= 1 or dt.day >= cycle_day:
        return f"{dt.year:04d}-{dt.month:02d}"
    prev = (dt.replace(day=1) - datetime.timedelta(days=1))
    return f"{prev.year:04d}-{prev.month:02d}"


def norm_period(text):
    m = re.match(r"^\s*(\d{4})[-/](\d{1,2})", text or "")
    return f"{m.group(1)}-{int(m.group(2)):02d}" if m else None


def parse_start(text):
    s = (text or "").strip()
    if not s:
        raise ValueError("empty")
    s = s.replace("Z", "+00:00") if s.endswith("Z") else s
    try:
        return datetime.datetime.fromisoformat(s.replace(" ", "T", 1) if "T" not in s and " " in s else s)
    except ValueError:
        raise ValueError(text)


def load_rules(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    table = data.get("rules", data) if isinstance(data, dict) else None
    if not isinstance(table, dict):
        raise ValueError("no rules object")
    rules, unverified = {}, False
    for key, entry in table.items():
        if not isinstance(entry, dict):
            raise ValueError(f"rule {key} is not an object")
        if entry.get("verified") is False:
            unverified = True
        val = entry.get("value", entry)
        if not isinstance(val, dict):
            raise ValueError(f"rule {key} has no value object")
        first, inc = val.get("first"), val.get("increment")
        if isinstance(inc, str) and "/" in inc:
            first, inc = inc.split("/", 1)
        try:
            price = Decimal(str(val["price_per_unit"]))
            unit = Decimal(str(val.get("unit_size", 1)))
            inc = Decimal(str(inc if inc is not None else 1))
            first = Decimal(str(first if first is not None else 0))
        except (KeyError, InvalidOperation) as exc:
            raise ValueError(f"rule {key}: bad or missing number ({exc})")
        if unit <= 0 or inc <= 0 or first < 0:
            raise ValueError(f"rule {key}: unit_size and increment must be above 0, first not below 0")
        rules[str(key).strip().lower()] = {"first": first, "increment": inc, "unit": unit, "price": price,
                                           "charge_zero": bool(val.get("charge_zero", False))}
    return rules, unverified


def rated_raw(raw, rule):
    if raw == 0 and not rule["charge_zero"]:
        return Decimal(0)
    if raw <= rule["first"]:
        return rule["first"] if rule["first"] > 0 else (raw / rule["increment"]).to_integral_value(ROUND_CEILING) * rule["increment"]
    extra = ((raw - rule["first"]) / rule["increment"]).to_integral_value(ROUND_CEILING) * rule["increment"]
    return rule["first"] + extra


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cdrs", help="CSV of call detail records, one row per record")
    p.add_argument("billed", help="CSV of billed usage: itemised lines with a record id, or a summary per account and period")
    p.add_argument("--rules", help="JSON rating rules per usage type (rounding increments and prices)")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--period", action="append", default=[], metavar="YYYY-MM", help="periods to reconcile (default: those in the billed file)")
    p.add_argument("--cycle-day", type=int, default=1, help="day of the month a bill cycle starts (default 1 = calendar month)")
    p.add_argument("--decimals", type=int, default=2, help="decimals amounts are rounded to (default 2)")
    p.add_argument("--tolerance", help="largest amount difference accepted as rounding (default one unit of the last decimal)")
    p.add_argument("--qty-tolerance", default="0.01", help="largest billed quantity difference accepted (default 0.01)")
    p.add_argument("--totals-only", action="store_true", help="summary billed file: compare totals only, record-level matching not wanted")
    p.add_argument("--out", help="write findings to this NEW csv file (refuses to overwrite)")
    args = p.parse_args()

    cdr_path, bill_path = pathlib.Path(args.cdrs), pathlib.Path(args.billed)
    for f in (cdr_path, bill_path):
        if not f.is_file():
            print(f"blocked: {f} does not exist or is not a file")
            return 2
    if args.out and pathlib.Path(args.out).exists():
        print(f"blocked: {args.out} exists; findings are only written to a new file")
        return 2
    if not 1 <= args.cycle_day <= 28:
        print("blocked: --cycle-day must be between 1 and 28")
        return 2
    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = (x.strip() for x in m.split("=", 1))
        if k not in CDR_ALIASES and k not in BILL_ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: "
                  f"{', '.join(sorted(set(CDR_ALIASES) | set(BILL_ALIASES)))}")
            return 2
        mapping[k] = v
    periods_wanted = set()
    for per in args.period:
        n = norm_period(per)
        if not n:
            print(f"blocked: --period {per!r} is not YYYY-MM")
            return 2
        periods_wanted.add(n)
    unit = Decimal(1).scaleb(-args.decimals)
    try:
        tol = Decimal(args.tolerance) if args.tolerance else unit
        qtol = Decimal(args.qty_tolerance)
    except InvalidOperation:
        print("blocked: --tolerance and --qty-tolerance must be numbers")
        return 2
    q = lambda d: d.quantize(unit, rounding=ROUND_HALF_UP)

    rules, rules_unverified = {}, False
    if args.rules:
        try:
            rules, rules_unverified = load_rules(args.rules)
        except (OSError, ValueError, AttributeError) as exc:
            print(f"blocked: cannot read the rules file {args.rules}: {exc}")
            return 2

    try:
        cdrs, cdr_headers, ccols = read(cdr_path, CDR_ALIASES, mapping)
        bills, bill_headers, bcols = read(bill_path, BILL_ALIASES, mapping)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read the input: {exc}")
        return 2
    need = [c for c in ("record_id", "account", "start") if c not in ccols]
    if need:
        print(f"CDR columns seen: {', '.join(cdr_headers) or '(none)'}")
        print(f"blocked: no {', '.join(need)} column in the CDR file; name it with --map {need[0]}=<header>")
        return 2
    itemised = "record_id" in bcols
    if "amount" not in bcols or (not itemised and not {"account", "period"} <= set(bcols)):
        print(f"billed columns seen: {', '.join(bill_headers) or '(none)'}")
        print("blocked: the billed file needs a record_id column (itemised) or account and period columns (summary), "
              "and an amount column; name them with --map")
        return 2
    if not cdrs:
        print(f"blocked: no records in {cdr_path}")
        return 2
    if not bills:
        print(f"blocked: no billed lines in {bill_path}")
        return 2

    print(f"cdr reconcile: {len(cdrs)} CDRs from {cdr_path.name}, {len(bills)} billed rows from {bill_path.name} "
          f"({'itemised by record id' if itemised else 'summary per account and period'})")
    print(f"rating: {args.rules or 'no rules file; the CDR rated amount column is used where present'}; "
          f"amounts {args.decimals} decimals, tolerance {tol}; quantity tolerance {qtol}")
    print(f"periods: {'cycles from day ' + str(args.cycle_day) if args.cycle_day > 1 else 'calendar months'} "
          "of the start time as written, no time zone conversion")
    if rules_unverified:
        print("note: the rules file marks its values as not verified; they are examples until you replace them")

    fails, unverified, warns, info, findings = [], [], [], [], []

    def fail(rid, acct, per, kind, text):
        fails.append(f"{kind}: {rid}: {text}")
        findings.append([rid, acct, per, kind, text])

    def nv(rid, acct, per, text):
        unverified.append(f"{rid}: {text}")
        findings.append([rid, acct, per, "not verified", text])

    # --- rate every CDR ---
    by_id, dup_ids = {}, set()
    for c in cdrs:
        rid = c.get("record_id") or f"(row {c['_row']})"
        c["id"] = rid
        try:
            c["dt"] = parse_start(c.get("start"))
            c["period"] = period_of(c["dt"], args.cycle_day)
        except ValueError as exc:
            c["dt"], c["period"] = None, None
            nv(rid, c.get("account"), "", f"unreadable start time {exc}")
        t = (c.get("type") or "").strip().lower()
        c["type_n"] = TYPE_OF.get(norm(t), norm(t) or "?")
        c["qty"] = c["amount"] = None
        c["why"] = ""
        try:
            if c["type_n"] == "voice":
                raw = seconds(c.get("duration"))
            elif c["type_n"] == "data":
                raw = dec(c.get("bytes"))
                if raw is None and (c.get("bytes_up") or c.get("bytes_down")):
                    raw = (dec(c.get("bytes_up")) or Decimal(0)) + (dec(c.get("bytes_down")) or Decimal(0))
            else:
                raw = Decimal(1)
            rated_col = dec(c.get("rated_amount"))
        except ValueError as exc:
            raw, rated_col = None, None
            c["why"] = f"unreadable number {exc}"
        c["raw"] = raw
        plan = (c.get("plan") or "").strip().lower()
        rule = rules.get(f"{plan}/{c['type_n']}") or rules.get(c["type_n"])
        if raw is not None and raw < 0:
            c["why"] = f"negative usage {raw}"
        elif rule and raw is not None:
            rr = rated_raw(raw, rule)
            c["qty"] = rr / rule["unit"]
            c["amount"] = q(c["qty"] * rule["price"])
            if rated_col is not None and abs(rated_col - c["amount"]) > tol:
                c["rated_conflict"] = rated_col
        elif rated_col is not None:
            c["amount"] = rated_col
        elif not c["why"]:
            c["why"] = (f"no rating rule for type '{c['type_n']}'" + (f" (plan {plan})" if plan else "")
                        + " and no rated amount on the CDR")
        if raw is None and not c["why"] and c["type_n"] in ("voice", "data"):
            c["why"] = f"no {'duration' if c['type_n'] == 'voice' else 'bytes'} on the CDR"
        if rid in by_id:
            dup_ids.add(rid)
            by_id[rid].append(c)
        else:
            by_id[rid] = [c]

    zoned = sum(1 for c in cdrs if c.get("dt") is not None and c["dt"].tzinfo is not None)
    if zoned:
        warns.append(f"{zoned} CDR start time(s) carry a time zone offset; the period uses the time as written, "
                     "so calls near midnight at a month end may belong to another bill period")
    for rid in sorted(dup_ids):
        nv(rid, by_id[rid][0].get("account"), by_id[rid][0].get("period") or "",
           f"record id appears {len(by_id[rid])} times in the CDR file; cannot tell which one was billed")

    bill_periods = set()
    for b in bills:
        b["period_n"] = norm_period(b.get("period"))
        if b["period_n"]:
            bill_periods.add(b["period_n"])
    scope = periods_wanted or bill_periods
    if not scope and not itemised:
        print("blocked: no readable period (YYYY-MM) in the billed file")
        return 2

    def chargeable(c):
        return c["amount"] is None or c["amount"] != 0 or (c["qty"] is not None and c["qty"] != 0)

    groups = {}  # (account, period) -> totals

    def g(acct, per):
        return groups.setdefault((acct or "?", per or "?"), {"cdr": 0, "bill": 0, "min_c": Decimal(0), "min_b": Decimal(0),
                                                          "mb_c": Decimal(0), "amt_c": Decimal(0), "amt_b": Decimal(0)})

    if itemised:
        lines_by_id = {}
        for b in bills:
            rid = b.get("record_id")
            if not rid:
                nv(f"(billed row {b['_row']})", b.get("account"), b.get("period_n") or "", "billed line without a record id")
                continue
            lines_by_id.setdefault(rid, []).append(b)
        out_of_scope = 0
        checked = 0
        for rid, cs in by_id.items():
            c = cs[0]
            in_scope = (c["period"] in scope) if scope else True
            if not in_scope and rid not in lines_by_id:
                out_of_scope += 1
                continue
            checked += 1
            acct, per = c.get("account"), c.get("period") or ""
            grp = g(acct, per)
            grp["cdr"] += 1
            if c["type_n"] == "voice" and c["qty"] is not None:
                grp["min_c"] += c["qty"]
            if c["type_n"] == "data" and c["qty"] is not None:
                grp["mb_c"] += c["qty"]
            if c["amount"] is not None:
                grp["amt_c"] += c["amount"]
            lines = lines_by_id.get(rid, [])
            if rid in dup_ids:
                continue
            if c.get("rated_conflict") is not None:
                fail(rid, acct, per, "mis-rated", f"the CDR says rated {c['rated_conflict']}, the rules give {c['amount']}")
            if not lines:
                if c["why"] and c["amount"] is None:
                    nv(rid, acct, per, f"not billed, and {c['why']}, so whether it is chargeable is unknown")
                elif chargeable(c):
                    fail(rid, acct, per, "unbilled", f"{c['type_n']} on {c.get('start')}, rated {c['amount']}, no billed line")
                continue
            if len(lines) > 1:
                total = sum((dec(x.get("amount")) or Decimal(0) for x in lines), Decimal(0))
                fail(rid, acct, per, "double-billed",
                     f"billed {len(lines)} times (rows {', '.join(str(x['_row']) for x in lines)}), {q(total)} in all")
            b = lines[0]
            if b.get("account") and acct and b["account"] != acct:
                fail(rid, acct, per, "wrong account", f"billed to {b['account']}, the CDR is for {acct}")
            if b.get("period_n") and per and b["period_n"] != per:
                fail(rid, acct, per, "wrong period", f"billed in {b['period_n']}, usage started {c.get('start')} ({per})")
            try:
                bq, ba = dec(b.get("quantity")), dec(b.get("amount"))
            except ValueError as exc:
                nv(rid, acct, per, f"unreadable billed number {exc}")
                continue
            for x in lines:
                try:
                    grp["bill"] += 1
                    grp["amt_b"] += dec(x.get("amount")) or Decimal(0)
                    if c["type_n"] == "voice":
                        grp["min_b"] += dec(x.get("quantity")) or Decimal(0)
                except ValueError:
                    pass
            if c["amount"] is None:
                nv(rid, acct, per, f"billed {ba}, but {c['why']}")
                continue
            if bq is not None and c["qty"] is not None and abs(bq - c["qty"]) > qtol:
                fail(rid, acct, per, "mis-rated", f"billed quantity {bq}, the rules give {c['qty'].normalize():f} "
                     f"({c['type_n']} {c['raw']} raw)")
            if ba is None:
                nv(rid, acct, per, "billed line has no amount")
            elif abs(ba - c["amount"]) > tol:
                fail(rid, acct, per, "mis-rated", f"billed {ba}, rated {c['amount']} (off by {q(abs(ba - c['amount']))})")
            elif ba != c["amount"]:
                info.append(f"{rid}: billed {ba} vs rated {c['amount']}, a rounding difference within {tol}")
        for rid, lines in lines_by_id.items():
            if rid not in by_id:
                b = lines[0]
                fail(rid, b.get("account"), b.get("period_n") or "", "no CDR",
                     f"billed {b.get('amount')} (row {b['_row']}) but no CDR has this record id")
        if out_of_scope:
            info.append(f"{out_of_scope} CDR(s) outside the periods {', '.join(sorted(scope))} were not reconciled "
                        "(not billed yet, or another period)")
        print(f"records reconciled: {checked}")
    else:
        has_type = "type" in bcols
        key = lambda acct, per, t: (acct or "?", per or "?", t if has_type else "*")
        want = {}
        for c in cdrs:
            if not c["period"] or c["period"] not in scope:
                continue
            k = key(c.get("account"), c["period"], c["type_n"])
            w = want.setdefault(k, {"count": 0, "qty": Decimal(0), "amt": Decimal(0), "unrated": 0})
            if not chargeable(c):
                continue
            w["count"] += 1
            if c["qty"] is not None:
                w["qty"] += c["qty"]
            if c["amount"] is None:
                w["unrated"] += 1
            else:
                w["amt"] += c["amount"]
        seen, skipped = set(), 0
        for b in bills:
            if not b["period_n"]:
                nv(f"(billed row {b['_row']})", b.get("account"), "", f"unreadable billed period {b.get('period')!r}")
                continue
            if b["period_n"] not in scope:
                skipped += 1
                continue
            t = TYPE_OF.get(norm(b.get("type") or ""), norm(b.get("type") or ""))
            k = key(b.get("account"), b.get("period_n"), t)
            label = f"{k[0]} {k[1]}" + (f" {k[2]}" if has_type else "")
            if k in seen:
                fail(label, k[0], k[1], "double-billed", f"the billed file has more than one row for {label}")
                continue
            seen.add(k)
            w = want.get(k)
            try:
                bc, bq, ba = dec(b.get("count")), dec(b.get("quantity")), dec(b.get("amount"))
            except ValueError as exc:
                nv(label, k[0], k[1], f"unreadable billed number {exc}")
                continue
            if not w or not w["count"]:
                fail(label, k[0], k[1], "no CDR", f"billed {ba} but no chargeable CDR for this group")
                continue
            if bc is not None and bc != w["count"]:
                fail(label, k[0], k[1], "unbilled" if bc < w["count"] else "double-billed",
                     f"billed {bc} records, the CDRs have {w['count']}")
            if bq is not None and has_type and abs(bq - w["qty"]) > qtol and not w["unrated"]:
                fail(label, k[0], k[1], "mis-rated", f"billed quantity {bq}, the rules give {w['qty'].normalize():f}")
            if w["unrated"]:
                nv(label, k[0], k[1], f"{w['unrated']} CDR(s) could not be rated, so the amount is not checked")
            elif ba is not None and abs(ba - w["amt"]) > tol:
                fail(label, k[0], k[1], "mis-rated", f"billed {ba}, rated {q(w['amt'])} (off by {q(abs(ba - w['amt']))})")
        for k, w in want.items():
            if k not in seen and w["count"]:
                label = f"{k[0]} {k[1]}" + (f" {k[2]}" if has_type else "")
                fail(label, k[0], k[1], "unbilled", f"{w['count']} chargeable CDR(s), rated {q(w['amt'])}, no billed row")
        if skipped:
            info.append(f"{skipped} billed row(s) outside the periods {', '.join(sorted(scope))} were not reconciled")
        if not args.totals_only:
            unverified.append("record level: the billed file has no record id, so unbilled, double-billed and mis-rated "
                              "single records cannot be listed; run with --totals-only if totals are all you need")
        print(f"groups reconciled: {len(set(want) | seen)}")

    if groups:
        print("per account and period (CDR count, billed lines, rated minutes CDR/billed, data MB rated, amount rated/billed):")
        for (acct, per), t in sorted(groups.items()):
            print(f"  {acct} {per}: {t['cdr']} CDRs, {t['bill']} billed, minutes {t['min_c'].normalize():f}/"
                  f"{t['min_b'].normalize():f}, data {q(t['mb_c'])} MB, amount {q(t['amt_c'])}/{q(t['amt_b'])}")

    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    if args.out:
        out = pathlib.Path(args.out)
        try:
            with open(out, "x", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["record_id", "account", "period", "finding", "detail"])
                w.writerows(findings)
            print(f"findings written to {out} ({len(findings)} rows)")
        except FileExistsError:
            print(f"blocked: {out} appeared while running; not overwritten")
            return 2
        except OSError as exc:
            print(f"blocked: cannot write {out}: {exc}")
            return 2
    print("note: rated values come from the rules file or the CDR's rated amount; whether a tariff is the agreed one is not checked")
    kinds = {}
    for f in findings:
        if f[3] != "not verified":
            kinds.setdefault(f[3], set()).add(f[0])
    if fails:
        summary = ", ".join(f"{len(ids)} {k} ({', '.join(sorted(ids)[:10])}{' ...' if len(ids) > 10 else ''})"
                            for k, ids in sorted(kinds.items()))
        print(f"RESULT fail: {summary}" + (f"; {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be reconciled; they are not a pass")
        return 2
    if itemised:
        print("RESULT pass: every chargeable CDR billed once, to the right account and period, at the rated quantity and amount")
    else:
        print("RESULT pass: counts, quantities and amounts match per account and period (totals only, records not matched)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
