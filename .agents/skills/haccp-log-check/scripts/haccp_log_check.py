#!/usr/bin/env python3
"""Check HACCP monitoring logs against the user's own HACCP plan. Read-only.

  haccp_log_check.py plan.json log.csv
  haccp_log_check.py plan.json log.csv --grace 10
  haccp_log_check.py plan.json log.csv --map ccp="Control point" --map value="Temp C"
  haccp_log_check.py plan.json log.csv --report haccp-report.json     (a NEW file; refuses to overwrite)

What it checks, per reading in the log:
  limit        the value is inside the CCP's limit from the plan: "min" and/or "max" for numbers
               (inclusive), or "accept": ["pass"] for results such as a metal detector check
  unit         if the log has a unit column, it matches the plan's unit (no conversion is done)
  deviation    every reading outside its limit has a corrective action AND a verification signature;
               a deviation that has both is listed as handled and does not fail the check
  frequency    per CCP, the time between two readings is not longer than the plan's frequency_minutes
               (+ grace_minutes in the plan, or --grace); readings are grouped by the batch/lot/shift
               column when there is one, otherwise by calendar day, so overnight stops are not gaps
  coverage     every CCP in the plan has at least one reading in the log
Readings with no monitor initials are a warning.

Plan file (JSON):
  {"ccps": {"CCP-1": {"name": "Cook", "unit": "C", "min": "75", "frequency_minutes": 60, "grace_minutes": 5},
            "CCP-3": {"name": "Metal detector", "accept": ["pass"], "frequency_minutes": 60}}}
references/plan-example.json shows the format. Its limits are made up; use the limits in your own plan.

Log columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: ccp timestamp date time value unit monitored_by corrective_action verified_by batch.
Times are "YYYY-MM-DD HH:MM" (or with T, or with seconds) unless --time-format is given.

It checks the log against the plan the user gives. It does not judge whether the plan's limits are right
for the food or meet any law. Not regulatory advice; a qualified person signs off.

Exit codes: 0 = pass, 1 = fail (an unhandled deviation, a missed check, a CCP with no readings),
            2 = not verified (a CCP with no limit or frequency, an unreadable value or time, a unit that
                differs, a CCP in the log that is not in the plan) or blocked (no plan, no log rows,
                columns it cannot map, a report file that exists). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

ALIASES = {
    "ccp": ["ccp", "ccp_id", "ccp_no", "control_point", "ccp_number"],
    "timestamp": ["timestamp", "datetime", "date_time", "recorded_at", "checked_at", "logged_at"],
    "date": ["date", "day", "log_date"],
    "time": ["time", "clock", "log_time"],
    "value": ["value", "reading", "result", "measurement", "temperature", "temp", "temp_c", "temp_f", "ph"],
    "unit": ["unit", "units", "uom"],
    "monitored_by": ["monitored_by", "checked_by", "initials", "operator", "recorded_by", "by"],
    "corrective_action": ["corrective_action", "action_taken", "corrective_action_taken", "action", "ca"],
    "verified_by": ["verified_by", "verifier", "verification", "verified", "reviewed_by", "supervisor"],
    "batch": ["batch", "lot", "batch_id", "lot_no", "shift", "run"],
}
FORMATS = ["%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def number(text):
    s = str(text).strip().replace(",", ".") if text is not None else ""
    if s == "":
        return None
    s = re.sub(r"\s*°?\s*[CFcf]$", "", s)
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(text)


def unit_key(text):
    return re.sub(r"^deg(rees)?_?", "", norm(text))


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


def parse_time(text, fmt):
    text = (text or "").strip()
    for f in ([fmt] if fmt else FORMATS):
        try:
            return datetime.datetime.strptime(text, f)
        except ValueError:
            continue
    raise ValueError(text)


def load_plan(path):
    """Return {ccp: spec} or raise ValueError with a reason."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read plan {path}: {exc}")
    ccps = data.get("ccps") if isinstance(data, dict) else None
    if isinstance(ccps, list):
        ccps = {str(c.get("id") or c.get("ccp")): c for c in ccps if isinstance(c, dict)}
    if not isinstance(ccps, dict) or not ccps:
        raise ValueError(f"plan {path.name} has no \"ccps\" entries")
    return {str(k).strip(): v for k, v in ccps.items() if isinstance(v, dict)}


def hm(t):
    return t.strftime("%Y-%m-%d %H:%M")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plan", type=pathlib.Path, help="the HACCP plan as JSON (CCPs, limits, frequency)")
    ap.add_argument("log", type=pathlib.Path, help="the monitoring log as CSV, one row per reading")
    ap.add_argument("--grace", type=int, default=0, help="minutes allowed beyond the planned frequency when the plan gives none (default 0)")
    ap.add_argument("--time-format", default=None, help="strptime format of the timestamp column, e.g. %%d/%%m/%%Y %%H:%%M")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a log column the script did not find")
    ap.add_argument("--report", type=pathlib.Path, default=None, help="write findings to this NEW JSON file")
    args = ap.parse_args()

    print(f"haccp-log-check: plan {args.plan}, log {args.log}")
    for p in (args.plan, args.log):
        if not p.exists():
            print(f"{p} does not exist")
            print(f"blocked: {p} does not exist; give the plan JSON and the log CSV")
            return 2
    if args.report and args.report.exists():
        print(f"blocked: report file {args.report} exists; the script does not overwrite files, give a new name")
        return 2
    mapping = {}
    for m in args.map:
        canon, _, header = m.partition("=")
        if canon not in ALIASES or not header:
            print(f"blocked: --map {m!r}: {canon!r} is not a canonical name ({' '.join(ALIASES)})")
            return 2
        mapping[canon] = header
    try:
        plan = load_plan(args.plan)
    except ValueError as exc:
        print(f"blocked: {exc}")
        return 2

    try:
        with open(args.log, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read the log {args.log} as UTF-8 CSV ({exc}); export it as CSV UTF-8")
        return 2
    cols = map_headers(headers, mapping)
    missing = [c for c in ("ccp", "value") if c not in cols]
    if "timestamp" not in cols and not ("date" in cols and "time" in cols):
        missing.append("timestamp (or date + time)")
    if missing:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no column for {', '.join(missing)}; name it with --map, e.g. --map ccp=\"Control point\"")
        return 2
    if not rows:
        print("blocked: the log has a header but no readings")
        return 2
    print("columns: " + ", ".join(f"{c}={cols[c]}" for c in ALIASES if c in cols))

    fails, nv, warns, handled = [], [], [], []
    kinds = {"unhandled deviations": 0, "missed checks": 0, "CCPs with no readings": 0}
    readings, unknown, untimed = {}, {}, set()
    for i, row in enumerate(rows, 2):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else ""
        ccp = get("ccp")
        if not ccp:
            nv.append(f"row {i}: no CCP named")
            continue
        try:
            when = parse_time(get("timestamp") if "timestamp" in cols else f"{get('date')} {get('time')}",
                              args.time_format)
        except ValueError as exc:
            nv.append(f"row {i} {ccp}: unreadable time {str(exc)!r}")
            untimed.add(ccp)
            continue
        where = f"{ccp} {hm(when)} (row {i})"
        spec = plan.get(ccp)
        if spec is None:
            unknown[ccp] = unknown.get(ccp, 0) + 1
            continue
        group = get("batch") or when.strftime("%Y-%m-%d")
        readings.setdefault(ccp, []).append((when, group, i))
        if not get("monitored_by") and "monitored_by" in cols:
            warns.append(f"{where}: no monitor initials")
        raw = get("value")
        unit = get("unit")
        if unit and spec.get("unit") and unit_key(unit) != unit_key(spec["unit"]):
            nv.append(f"{where}: unit {unit!r} differs from the plan's {spec['unit']!r}; not converted")
            continue
        accept = spec.get("accept")
        lo, hi = spec.get("min"), spec.get("max")
        if accept:
            if not raw:
                nv.append(f"{where}: no result recorded")
                continue
            ok = raw.lower() in {str(a).lower() for a in accept}
            limit = "accept " + "/".join(str(a) for a in accept)
            shown = repr(raw)
        elif lo is not None or hi is not None:
            try:
                v = number(raw)
                lo_d = Decimal(str(lo)) if lo is not None else None
                hi_d = Decimal(str(hi)) if hi is not None else None
            except (ValueError, InvalidOperation):
                nv.append(f"{where}: unreadable value or limit {raw!r}")
                continue
            if v is None:
                nv.append(f"{where}: no value recorded")
                continue
            ok = (lo_d is None or v >= lo_d) and (hi_d is None or v <= hi_d)
            limit = " and ".join(x for x in ((f"min {lo}" if lo is not None else ""),
                                             (f"max {hi}" if hi is not None else "")) if x)
            shown = f"{v}{(' ' + spec['unit']) if spec.get('unit') else ''}"
        else:
            nv.append(f"{where}: the plan gives no min, max or accept for {ccp}")
            continue
        if ok:
            continue
        lacks = []
        if not get("corrective_action"):
            lacks.append("no corrective action")
        if not get("verified_by"):
            lacks.append("no verification signature")
        if lacks:
            kinds["unhandled deviations"] += 1
            fails.append(f"{where}: {shown} outside limit ({limit}); " + " and ".join(lacks))
        else:
            handled.append(f"{where}: {shown} outside limit ({limit}); action {get('corrective_action')!r}, "
                           f"verified by {get('verified_by')}")

    for ccp, n in sorted(unknown.items()):
        nv.append(f"{ccp}: {n} reading(s) in the log, but {ccp} is not in the plan; no limit to check against")

    total = sum(len(v) for v in readings.values())
    print(f"checked {total} readings for {len(readings)} of {len(plan)} CCPs in the plan")
    for ccp, spec in plan.items():
        got = sorted(readings.get(ccp, []))
        name = spec.get("name", "")
        if not got:
            kinds["CCPs with no readings"] += 1
            fails.append(f"{ccp}{(' ' + name) if name else ''}: no readings in the log")
            continue
        freq = spec.get("frequency_minutes")
        if freq is None:
            nv.append(f"{ccp}: the plan gives no frequency_minutes; monitoring frequency not checked")
            print(f"  {ccp}{(' ' + name) if name else ''}: {len(got)} readings; frequency not in plan")
            continue
        try:
            freq = int(freq)
            grace = int(spec.get("grace_minutes", args.grace))
        except (TypeError, ValueError):
            nv.append(f"{ccp}: frequency_minutes or grace_minutes is not a whole number")
            continue
        gaps = 0
        for (a, ga, _), (b, gb, _) in zip(got, got[1:]):
            if ga != gb:
                continue
            mins = int((b - a).total_seconds() // 60)
            if mins > freq + grace and ccp in untimed:
                nv.append(f"{ccp}: {mins} min between {hm(a)} and {hm(b)}; a reading with an unreadable time "
                          f"may fall in this gap")
            elif mins > freq + grace:
                gaps += 1
                kinds["missed checks"] += 1
                fails.append(f"{ccp}{(' ' + name) if name else ''}: {mins} min between {hm(a)} and {hm(b)} "
                             f"(plan: every {freq} min, grace {grace}); missed check")
        groups = len({g for _, g, _ in got})
        print(f"  {ccp}{(' ' + name) if name else ''}: {len(got)} readings in {groups} group(s), every {freq} min planned, {gaps} gap(s)")

    for line in handled:
        print(f"DEVIATION handled {line}")
    for line in warns:
        print(f"WARN {line}")
    for line in nv:
        print(f"NOT VERIFIED {line}")
    for line in fails:
        print(f"FAIL {line}")
    print("The limits are the ones in the plan file given; whether they are right is for the HACCP team. "
          "Not regulatory advice.")

    if args.report:
        try:
            with open(args.report, "x", encoding="utf-8") as fh:
                json.dump({"plan": str(args.plan), "log": str(args.log), "fail": fails, "not_verified": nv,
                           "warn": warns, "deviations_handled": handled}, fh, indent=2)
            print(f"report written to {args.report}")
        except FileExistsError:
            print(f"blocked: report file {args.report} exists")
            return 2

    if fails:
        print("RESULT fail: " + ", ".join(f"{k} {n}" for k, n in kinds.items() if n))
        return 1
    if nv:
        print(f"RESULT not verified: {len(nv)} item(s) could not be checked")
        return 2
    extra = f"; {len(handled)} deviation(s) handled" if handled else ""
    print(f"RESULT pass: every reading in limit or handled, no missed checks{extra}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
