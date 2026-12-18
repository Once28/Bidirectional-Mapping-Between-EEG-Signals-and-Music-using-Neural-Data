#!/usr/bin/env python3
"""Test a billing engine's tariff maths: compare its bills with a table of expected bills, and recompute every
component from the tariff and the usage profile so each difference is shown. Read-only.

  tariff_test.py --cases cases.csv --tariffs tariffs.json --bills billing_output.csv
  tariff_test.py --cases cases.csv --tariffs tariffs.json --bills out.csv --interval-minutes 15 --out diffs.csv

Inputs
  --cases    CSV, one row per test case. Columns:
               case       the test case id (also: case_id, test_case, scenario, id)
               tariff     the tariff name, a key in --tariffs
               usage      path to an interval usage CSV, relative to the cases file (optional)
               kwh        total kWh, used when there is no usage file (TOU and demand then cannot be recomputed)
               days       days in the billing period (default: distinct dates in the usage file)
               fixed energy tou demand tax total   the expected amount of each component (blank = not stated)
  usage CSV  timestamp (interval start, YYYY-MM-DD HH:MM) and kwh per interval; an optional kw column is used
             for demand. The interval length comes from --interval-minutes or the most common step.
  --tariffs  JSON: {"tariffs": {"NAME": {...}}} or {"NAME": {...}}. A tariff may have:
               fixed   {"per_day": "0.50"} and/or {"per_bill": "10.00"}
               energy  {"rate": "0.10"} per kWh on all kWh, or {"blocks": [{"up_to": "500", "rate": "0.10"},
                       {"rate": "0.15"}]} with cumulative kWh limits per bill (not prorated)
               tou     {"periods": [{"name": "peak", "days": "weekday", "start": "16:00", "end": "21:00",
                       "rate": "0.30", "months": [6, 7, 8]}], "default_rate": "0.12"}; days is weekday, weekend,
                       all or a list like ["mon", "sat"]; the first period that matches an interval start wins;
                       "holidays": ["2026-12-25"] at the tariff level counts those dates as weekend
               demand  {"rate_per_kw": "12.00", "periods": ["peak"]}: highest kW in the bill (kwh x 60 / interval
                       minutes, or the kw column), only in the named TOU periods if given
               taxes   [{"name": "sales tax", "percent": "5", "on": ["fixed", "energy", "tou", "demand"]}]
             Keys it does not model (a ratchet, a minimum bill) make that tariff's cases not verified.
  --bills    the billing engine's output: wide (case plus component columns) or long (case, component, amount).

Rounding: each charge is rounded to --decimals (half up); each tax is worked out on the rounded charges and
rounded; total = charges + taxes. Differences within --tolerance are listed as rounding, not failures.

What it checks, per case and per component (fixed, energy, tou, demand, tax, total):
  billed vs expected      the billing output against the expected table
  expected vs recomputed  the expected table against the tariff file (a wrong test case is a finding too)
  billed vs recomputed    where the table leaves a component blank
  billed total            the billing output's total against the sum of its own components
It checks arithmetic against the tariff file you give. Whether that file matches the approved, current tariff
is not checked. Not billing, legal or regulatory advice.

--out FILE writes the comparison as a new CSV; it refuses to overwrite.

Exit codes: 0 = pass, 1 = fail (a component differs), 2 = not verified (a case or component could not be
            recomputed or compared) or blocked (a file missing or unreadable, columns it cannot find).
            The last line printed is the result.
"""
import argparse
import collections
import csv
import datetime
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
DEFAULTS_FILE = HERE.parent / "references" / "defaults.json"

CHARGES = ["fixed", "energy", "tou", "demand"]
COMPONENTS = CHARGES + ["tax", "total"]
ALIASES = {
    "case": ["case", "case_id", "test_case", "scenario", "id", "test"],
    "tariff": ["tariff", "tariff_code", "rate_plan", "plan", "rate"],
    "usage": ["usage", "usage_file", "profile", "usage_profile", "load_profile"],
    "kwh": ["kwh", "total_kwh", "usage_kwh", "consumption_kwh"],
    "days": ["days", "billing_days", "period_days"],
    "fixed": ["fixed", "fixed_charge", "service_charge", "standing_charge", "basic_charge"],
    "energy": ["energy", "energy_charge", "kwh_charge", "usage_charge"],
    "tou": ["tou", "time_of_use", "tou_charge", "time_of_use_charge"],
    "demand": ["demand", "demand_charge", "kw_charge"],
    "tax": ["tax", "taxes", "tax_total", "total_tax"],
    "total": ["total", "total_bill", "bill_total", "amount_due", "grand_total"],
    "component": ["component", "charge", "line", "item"],
    "amount": ["amount", "value", "charge_amount"],
    "timestamp": ["timestamp", "time", "datetime", "interval_start", "start", "ts", "date_time"],
    "kw": ["kw", "demand_kw"],
}
USAGE_KWH = ["kwh", "energy_kwh", "consumption", "usage", "value", "kwh_delivered"]
KNOWN = {
    "tariff": {"fixed", "energy", "tou", "demand", "taxes", "holidays", "currency", "name", "about", "source",
               "checked", "verified", "note", "notes", "description"},
    "fixed": {"per_day", "per_bill"},
    "energy": {"rate", "blocks"},
    "tou": {"periods", "default_rate"},
    "demand": {"rate_per_kw", "periods"},
    "period": {"name", "days", "start", "end", "rate", "months"},
    "block": {"up_to", "rate"},
    "tax": {"name", "percent", "on"},
}
DAYNAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def dec(value):
    """Decimal from a JSON or CSV value; None if empty; ValueError if unreadable."""
    if value is None:
        return None
    s = str(value).strip()
    if s == "":
        return None
    s = re.sub(r"^[^\d\-\.]+", "", s).replace(",", "").rstrip("%").strip()
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(str(value))


def find_cols(headers, names):
    normed = {norm(h): h for h in headers}
    out = {}
    for canon in names:
        for alias in ALIASES[canon]:
            if alias in normed and normed[alias] not in out.values():
                out[canon] = normed[alias]
                break
    return out


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        return reader.fieldnames or [], list(reader)


def parse_ts(text):
    s = str(text).strip().replace("Z", "")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.datetime.strptime(s, fmt)
        except ValueError:
            pass
    try:
        return datetime.datetime.fromisoformat(s).replace(tzinfo=None)
    except ValueError:
        raise ValueError(text)


def hhmm(text):
    h, m = str(text).split(":")[:2]
    return int(h) * 60 + int(m)


def read_usage(path, interval_minutes):
    """Return (rows of (datetime, kwh, kw or None), minutes, notes) or raise ValueError with a reason."""
    headers, rows = read_csv(path)
    normed = {norm(h): h for h in headers}
    ts_col = next((normed[a] for a in ALIASES["timestamp"] if a in normed), None)
    kwh_col = next((normed[a] for a in USAGE_KWH if a in normed), None)
    kw_col = next((normed[a] for a in ALIASES["kw"] if a in normed), None)
    if not ts_col or not kwh_col:
        raise ValueError(f"needs timestamp and kwh columns; saw {', '.join(headers) or '(none)'}")
    out = []
    for i, r in enumerate(rows, 2):
        try:
            ts = parse_ts(r.get(ts_col, ""))
            kwh = dec(r.get(kwh_col))
            kw = dec(r.get(kw_col)) if kw_col else None
        except ValueError as exc:
            raise ValueError(f"row {i}: unreadable value {exc}")
        if kwh is None:
            raise ValueError(f"row {i}: empty kwh")
        out.append((ts, kwh, kw))
    if not out:
        raise ValueError("no rows")
    out.sort(key=lambda t: t[0])
    notes = []
    steps = collections.Counter(int((b[0] - a[0]).total_seconds() // 60) for a, b in zip(out, out[1:]))
    minutes = interval_minutes
    if minutes is None and steps:
        minutes = steps.most_common(1)[0][0]
    if steps and len(steps) > 1:
        odd = sum(n for s, n in steps.items() if s != minutes)
        notes.append(f"{odd} step(s) between readings are not {minutes} minutes (gaps or duplicates); "
                     "check the profile with meter-data-check if installed")
    return out, minutes, notes


def load_tariffs(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("top level is not an object")
    table = data.get("tariffs", data)
    if not isinstance(table, dict):
        raise ValueError("'tariffs' is not an object")
    return {str(k).strip().upper(): v for k, v in table.items() if isinstance(v, dict)}


def day_matches(spec, ts, holidays):
    wd = ts.weekday()
    is_weekend = wd >= 5 or ts.date().isoformat() in holidays
    if spec in (None, "all", "any"):
        return True
    if spec == "weekday":
        return not is_weekend
    if spec == "weekend":
        return is_weekend
    if isinstance(spec, list):
        names = [str(d).lower()[:3] for d in spec]
        if ts.date().isoformat() in holidays:
            return "sat" in names or "sun" in names
        return DAYNAMES[wd] in names
    raise ValueError(f"days {spec!r}")


def period_of(periods, ts, holidays):
    minute = ts.hour * 60 + ts.minute
    for p in periods:
        if p.get("months") and ts.month not in [int(m) for m in p["months"]]:
            continue
        if not day_matches(p.get("days", "all"), ts, holidays):
            continue
        start, end = hhmm(p.get("start", "00:00")), hhmm(p.get("end", "24:00"))
        inside = start <= minute < end if start < end else (minute >= start or minute < end)
        if inside:
            return p
    return None


def recompute(tariff, usage, minutes, kwh_total, days, q):
    """Return ({component: Decimal or None}, [reasons a component is not verified], [detail lines])."""
    res, nv, detail = {c: q(Decimal(0)) for c in COMPONENTS}, [], []
    unknown = sorted(set(tariff) - KNOWN["tariff"])
    for part in ("fixed", "energy", "tou", "demand"):
        if isinstance(tariff.get(part), dict):
            unknown += [f"{part}.{k}" for k in sorted(set(tariff[part]) - KNOWN[part])]
    for part, key, kind in (("tou", "periods", "period"), ("energy", "blocks", "block")):
        for item in (tariff.get(part) or {}).get(key) or []:
            if isinstance(item, dict):
                unknown += [f"{part}.{key}.{k}" for k in sorted(set(item) - KNOWN[kind])]
    for item in tariff.get("taxes") or []:
        if isinstance(item, dict):
            unknown += [f"taxes.{k}" for k in sorted(set(item) - KNOWN["tax"])]
    unknown = sorted(set(unknown))
    if unknown:
        nv.append(f"tariff keys the script does not model: {', '.join(unknown)}")
        return {c: None for c in COMPONENTS}, nv, detail
    holidays = {str(h) for h in tariff.get("holidays", [])}
    if usage is not None:
        kwh_total = sum((u[1] for u in usage), Decimal(0))
    # fixed
    fx = tariff.get("fixed")
    if fx:
        amount = dec(fx.get("per_bill")) or Decimal(0)
        if fx.get("per_day") is not None:
            if days is None:
                res["fixed"] = None
                nv.append("fixed: per-day charge but no days (no days column and no usage file)")
            else:
                amount += dec(fx["per_day"]) * days
        if res["fixed"] is not None:
            res["fixed"] = q(amount)
            parts = ([f"{fx['per_bill']} per bill"] if fx.get("per_bill") is not None else []) + \
                ([f"{fx['per_day']} x {days} days"] if fx.get("per_day") is not None else [])
            detail.append(f"fixed: {' + '.join(parts)} = {res['fixed']}")
    # energy
    en = tariff.get("energy")
    if en:
        if kwh_total is None:
            res["energy"] = None
            nv.append("energy: no usage file and no kwh")
        elif "blocks" in en:
            left, used, amount, parts = kwh_total, Decimal(0), Decimal(0), []
            for b in en["blocks"]:
                cap = dec(b.get("up_to"))
                size = left if cap is None else min(left, max(cap - used, Decimal(0)))
                amount += size * dec(b["rate"])
                if size:
                    parts.append(f"{size} x {b['rate']}")
                left -= size
                used += size
                if left <= 0:
                    break
            if left > 0:
                res["energy"] = None
                nv.append(f"energy: {left} kWh above the last block limit and no open block")
            else:
                res["energy"] = q(amount)
                detail.append(f"energy: {kwh_total} kWh in blocks: {' + '.join(parts) or '0'}")
        else:
            res["energy"] = q(kwh_total * dec(en["rate"]))
            detail.append(f"energy: {kwh_total} kWh x {en['rate']}")
    # time of use
    tou = tariff.get("tou")
    if tou:
        if usage is None:
            res["tou"] = None
            nv.append("tou: needs an interval usage file")
        else:
            by, unmatched = collections.OrderedDict(), 0
            default = dec(tou.get("default_rate"))
            for ts, kwh, _ in usage:
                p = period_of(tou.get("periods", []), ts, holidays)
                if p is None:
                    if default is None:
                        unmatched += 1
                        continue
                    name, rate = "default", default
                else:
                    name, rate = p.get("name", "period"), dec(p["rate"])
                k, _r = by.get(name, (Decimal(0), rate))
                by[name] = (k + kwh, rate)
            if unmatched:
                res["tou"] = None
                nv.append(f"tou: {unmatched} interval(s) match no period and there is no default_rate")
            else:
                res["tou"] = q(sum((k * r for k, r in by.values()), Decimal(0)))
                detail.append("tou: " + ", ".join(f"{n} {k} kWh x {r}" for n, (k, r) in by.items()))
    # demand
    dm = tariff.get("demand")
    if dm:
        if usage is None:
            res["demand"] = None
            nv.append("demand: needs an interval usage file")
        elif minutes in (None, 0) and not all(u[2] is not None for u in usage):
            res["demand"] = None
            nv.append("demand: interval length unknown (one reading); give --interval-minutes")
        else:
            names = dm.get("periods")
            if names:
                defined = {p.get("name") for p in (tariff.get("tou") or {}).get("periods", [])}
                missing = [n for n in names if n not in defined]
                if missing:
                    res["demand"] = None
                    nv.append(f"demand: periods {', '.join(missing)} are not TOU periods in this tariff")
            peak, at = None, None
            for ts, kwh, kw in (usage if res["demand"] is not None else []):
                if names:
                    p = period_of(tariff.get("tou", {}).get("periods", []), ts, holidays)
                    if not p or p.get("name") not in names:
                        continue
                value = kw if kw is not None else kwh * Decimal(60) / Decimal(minutes)
                if peak is None or value > peak:
                    peak, at = value, ts
            if res["demand"] is not None:
                peak = peak or Decimal(0)
                res["demand"] = q(peak * dec(dm["rate_per_kw"]))
                detail.append(f"demand: peak {peak.normalize():f} kW at {at} x {dm['rate_per_kw']}"
                          + (f" (periods {', '.join(names)})" if names else ""))
    # taxes
    taxes = tariff.get("taxes") or []
    tax_sum = Decimal(0)
    for t in taxes:
        on = t.get("on") or CHARGES
        if any(res.get(c) is None for c in on):
            res["tax"] = None
            nv.append(f"tax {t.get('name', '')}: a charge it applies to could not be recomputed")
            break
        base = sum((res[c] for c in on), Decimal(0))
        amount = q(base * dec(t["percent"]) / Decimal(100))
        tax_sum += amount
        detail.append(f"tax {t.get('name', '')}: {t['percent']}% of {base} = {amount}")
    if res["tax"] is not None:
        res["tax"] = tax_sum
    if any(res[c] is None for c in CHARGES + ["tax"]):
        res["total"] = None
    else:
        res["total"] = sum((res[c] for c in CHARGES + ["tax"]), Decimal(0))
    return res, nv, detail


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cases", required=True, help="CSV of test cases with expected bill components")
    p.add_argument("--tariffs", required=True, help="JSON file of tariffs")
    p.add_argument("--bills", required=True, help="the billing engine's output, wide or long CSV")
    p.add_argument("--decimals", type=int, help="decimals each charge is rounded to (default from references)")
    p.add_argument("--tolerance", help="largest difference accepted as rounding (default one unit of the last decimal)")
    p.add_argument("--interval-minutes", type=int, help="length of one usage interval (default: most common step)")
    p.add_argument("--out", help="write the comparison to this NEW CSV file (refuses to overwrite)")
    args = p.parse_args()

    for label, path in (("cases", args.cases), ("tariffs", args.tariffs), ("bills", args.bills)):
        if not pathlib.Path(path).is_file():
            print(f"blocked: the {label} file {path} does not exist")
            return 2
    if args.out and pathlib.Path(args.out).exists():
        print(f"blocked: {args.out} exists; give a new file name for --out")
        return 2
    try:
        defaults = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))
        def_decimals = int(defaults["decimals"]["value"])
    except (OSError, ValueError, KeyError, TypeError):
        def_decimals = 2
    decimals = args.decimals if args.decimals is not None else def_decimals
    unit = Decimal(1).scaleb(-decimals)
    try:
        tol = Decimal(args.tolerance) if args.tolerance else unit
    except InvalidOperation:
        print(f"blocked: --tolerance {args.tolerance!r} is not a number")
        return 2
    q = lambda d: d.quantize(unit, rounding=ROUND_HALF_UP)

    try:
        tariffs = load_tariffs(args.tariffs)
    except (OSError, ValueError) as exc:
        print(f"blocked: cannot read the tariffs file {args.tariffs}: {exc}")
        return 2
    try:
        c_head, c_rows = read_csv(args.cases)
        b_head, b_rows = read_csv(args.bills)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read a CSV: {exc}")
        return 2
    ccols = find_cols(c_head, ["case", "tariff", "usage", "kwh", "days"] + COMPONENTS)
    if "case" not in ccols or "tariff" not in ccols:
        print(f"columns seen in cases: {', '.join(c_head) or '(none)'}")
        print("blocked: the cases file needs a case column and a tariff column")
        return 2
    if not any(c in ccols for c in COMPONENTS):
        print(f"columns seen in cases: {', '.join(c_head)}")
        print("blocked: the cases file has no expected amounts (fixed, energy, tou, demand, tax, total)")
        return 2
    bcols = find_cols(b_head, ["case", "component", "amount"] + COMPONENTS)
    if "case" not in bcols:
        print(f"columns seen in bills: {', '.join(b_head) or '(none)'}")
        print("blocked: the billing output needs a case column")
        return 2

    fails, unverified, warns, info = [], [], [], []
    billed, bill_has = {}, set()
    long_form = "component" in bcols and "amount" in bcols
    for i, r in enumerate(b_rows, 2):
        cid = (r.get(bcols["case"]) or "").strip()
        if not cid:
            continue
        slot = billed.setdefault(cid, {})
        items = []
        if long_form:
            comp = norm(r.get(bcols["component"]) or "")
            canon = next((c for c in COMPONENTS if comp == c or comp in ALIASES[c]), None)
            if canon is None:
                warns.append(f"bills row {i}: component {comp!r} is not one of {', '.join(COMPONENTS)}; ignored")
                continue
            items.append((canon, r.get(bcols["amount"])))
        else:
            if cid in billed and slot:
                fails.append(f"{cid}: the billing output has more than one row for this case")
                continue
            items = [(c, r.get(bcols[c])) for c in COMPONENTS if c in bcols]
        for canon, raw in items:
            try:
                val = dec(raw)
            except ValueError as exc:
                unverified.append(f"{cid} {canon}: unreadable billed amount {exc}")
                slot.setdefault("_unreadable", set()).add(canon)
                continue
            if val is None:
                continue
            if canon in slot:
                fails.append(f"{cid} {canon}: billed twice ({slot[canon]} and {val})")
                continue
            slot[canon] = val
            bill_has.add(canon)

    base = pathlib.Path(args.cases).resolve().parent
    print(f"tariff test: {len(c_rows)} case(s) from {args.cases}, {len(tariffs)} tariff(s), bills from {args.bills}")
    print(f"rounding: each charge to {decimals} decimals half up, taxes on rounded charges; tolerance {tol}")
    table, clean, seen = [], 0, set()
    for i, r in enumerate(c_rows, 2):
        cid = (r.get(ccols["case"]) or "").strip()
        if not cid:
            continue
        if cid in seen:
            fails.append(f"{cid}: the cases file has this case twice (row {i})")
            continue
        seen.add(cid)
        before = (len(fails), len(unverified))
        tname = (r.get(ccols["tariff"]) or "").strip()
        expected = {}
        for c in COMPONENTS:
            if c in ccols:
                try:
                    v = dec(r.get(ccols[c]))
                except ValueError as exc:
                    unverified.append(f"{cid} {c}: unreadable expected amount {exc}")
                    continue
                if v is not None:
                    expected[c] = v
        usage, minutes, days, kwh_total = None, args.interval_minutes, None, None
        try:
            days = dec(r.get(ccols["days"])) if "days" in ccols else None
            kwh_total = dec(r.get(ccols["kwh"])) if "kwh" in ccols else None
        except ValueError as exc:
            unverified.append(f"{cid}: unreadable days or kwh {exc}")
        ufile = (r.get(ccols["usage"]) or "").strip() if "usage" in ccols else ""
        if ufile:
            upath = (base / ufile) if not pathlib.Path(ufile).is_absolute() else pathlib.Path(ufile)
            try:
                usage, minutes, notes = read_usage(upath, args.interval_minutes)
                warns.extend(f"{cid}: {n}" for n in notes)
                if days is None:
                    days = Decimal(len({u[0].date() for u in usage}))
                total = sum((u[1] for u in usage), Decimal(0))
                if kwh_total is not None and abs(kwh_total - total) > Decimal("0.001"):
                    warns.append(f"{cid}: kwh column says {kwh_total} but the usage file sums to {total}; the file is used")
            except (OSError, UnicodeDecodeError, csv.Error) as exc:
                unverified.append(f"{cid}: cannot read usage file {ufile}: {exc}")
                usage = None
            except ValueError as exc:
                unverified.append(f"{cid}: usage file {ufile}: {exc}")
                usage = None
        rec = {c: None for c in COMPONENTS}
        tariff = tariffs.get(tname.upper())
        if tariff is None:
            unverified.append(f"{cid}: tariff {tname!r} is not in {args.tariffs}, so nothing could be recomputed")
            detail = []
        elif ufile and usage is None:
            detail = []
        else:
            try:
                rec, nv, detail = recompute(tariff, usage, minutes, kwh_total, days, q)
            except (ValueError, KeyError, TypeError) as exc:
                rec, nv, detail = {c: None for c in COMPONENTS}, [f"tariff {tname} could not be read: {exc!r}"], []
            unverified.extend(f"{cid}: {n}" for n in nv)
        bill = billed.get(cid)
        print(f"\ncase {cid} (tariff {tname or '?'}"
              + (f", {len(usage)} intervals of {minutes} min" if usage else "")
              + (f", {days} days" if days is not None else "") + ")")
        for d in detail:
            print(f"  {d}")
        if bill is None:
            unverified.append(f"{cid}: no bill for this case in the billing output")
            bill = {}
        missing_part = False
        print(f"  {'component':<10}{'billed':>12}{'expected':>12}{'recomputed':>12}  status")
        for c in COMPONENTS:
            act, exp, rc = bill.get(c), expected.get(c), rec.get(c)
            status = []
            if exp is not None and rc is not None and abs(exp - rc) > tol:
                fails.append(f"{cid} {c}: the expected table says {exp} but the tariff recomputes to {rc}"
                             + (f"; the billing output ({act}) agrees with the recomputation" if act is not None and abs(act - rc) <= tol else ""))
                status.append("EXPECTED WRONG?")
            ref = exp if exp is not None else rc
            bill_matches_rec = act is not None and rc is not None and abs(act - rc) <= tol
            if "EXPECTED WRONG?" in status and bill_matches_rec:
                pass
            elif act is not None and ref is not None:
                diff = act - ref
                if abs(diff) > tol:
                    against = "expected" if exp is not None else "recomputed"
                    fails.append(f"{cid} {c}: billed {act}, {against} {ref} (difference {diff:+})"
                                 + (f"; recomputed {rc}" if exp is not None and rc is not None else ""))
                    status.append(f"DIFF {diff:+}")
                elif diff:
                    info.append(f"{cid} {c}: billed {act} vs {ref}, a rounding difference within {tol}")
                    status.append("rounding")
            elif act is None and ref is not None and (ref != 0 or c in bill_has):
                missing_part = True
                if bill and c not in bill.get("_unreadable", ()):
                    unverified.append(f"{cid} {c}: the billing output has no {c} amount (expected {ref})")
                    status.append("not billed")
            elif ref is None and act is not None:
                unverified.append(f"{cid} {c}: billed {act}, but there is no expected amount and it could not be recomputed")
                status.append("not verified")
            if not status:
                status.append("ok")
            fmt = lambda v: "-" if v is None else str(v)
            print(f"  {c:<10}{fmt(act):>12}{fmt(exp):>12}{fmt(rc):>12}  {' '.join(status)}")
            table.append({"case": cid, "component": c, "billed": fmt(act), "expected": fmt(exp),
                          "recomputed": fmt(rc), "status": " ".join(status)})
        parts = [bill[c] for c in CHARGES + ["tax"] if c in bill]
        if "total" in bill and parts and not missing_part:
            s = sum(parts, Decimal(0))
            if abs(s - bill["total"]) > tol:
                fails.append(f"{cid} total: the billing output's total {bill['total']} is not the sum of its own components {s}")
        if (len(fails), len(unverified)) == before:
            clean += 1
    for cid in sorted(set(billed) - seen):
        warns.append(f"{cid}: in the billing output but not in the cases file; not checked")

    if args.out:
        try:
            with open(args.out, "x", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=["case", "component", "billed", "expected", "recomputed", "status"])
                w.writeheader()
                w.writerows(table)
            print(f"\nwrote {args.out}")
        except FileExistsError:
            print(f"blocked: {args.out} exists; give a new file name for --out")
            return 2

    print(f"\ncases that check out: {clean} of {len(seen)}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: checked against the tariff file given; whether it matches the approved, current tariff is not checked")
    if not seen:
        print("blocked: no test cases found in the cases file")
        return 2
    if fails:
        print(f"RESULT fail: {len(fails)} difference(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those cases are not a pass")
        return 2
    print(f"RESULT pass: {len(seen)} case(s), every component matches the expected table and the recomputation")
    return 0


if __name__ == "__main__":
    sys.exit(main())
