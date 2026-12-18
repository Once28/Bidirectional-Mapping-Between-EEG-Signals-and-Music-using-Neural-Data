#!/usr/bin/env python3
"""Check temperature logger data per shipment or storage unit against an allowed range. Read-only.

  cold_chain_check.py readings.csv --min 0 --max 5 --tolerance-minutes 30
  cold_chain_check.py loggers/ --profile chilled-example          a folder of CSVs, one unit per file
  cold_chain_check.py readings.csv --max -18 --scale C --max-gap-minutes 20
  cold_chain_check.py readings.csv --min 32 --max 41 --scale F --map temperature="Probe 1"

Input: a CSV with one row per reading: a timestamp, a temperature and (optionally) the shipment, logger or
storage unit it belongs to. Without a unit column each file is one unit, named after the file.
Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: unit time temperature.

What it checks, per unit (readings are sorted by time first):
  range       each reading inside --min..--max (inclusive). An excursion runs from the first reading outside
              the range to the first reading back inside it; its length is the time between the two
  tolerance   the excursions of a unit, summed, against --tolerance-minutes (default 0: any time outside fails)
  single      each excursion against --max-excursion-minutes, when given
  open end    a unit whose last reading is still outside the range fails
  gaps        a step between two readings longer than --max-gap-minutes (default: 2 x the unit's median
              logging interval) fails: the temperature in that time is not known
  jumps       a change faster than --max-rate degrees per minute between two readings fails as implausible
              (a sensor fault, a probe moved, readings from two loggers mixed up)
Not verified: a row whose time or temperature cannot be read, a unit with fewer than two readings, a unit that
mixes timestamps with and without a time zone.

--profile takes a named range from references/limits.json. Those profiles are made-up examples, not the
limits of any regulation or contract; the script says so when one is used. The range you check against
belongs in your own HACCP plan, product specification or carrier contract. Not regulatory or food-safety
advice: what happens to product after an excursion is decided by a qualified person.

Times are ISO 8601 (2026-11-03 08:15, 2026-11-03T08:15:00Z) unless --time-format is given.
Temperatures are read in --scale (C by default); --min, --max and --max-rate are in the same scale.

Exit codes: 0 = pass, 1 = fail (time out of range over tolerance, an excursion too long or still open,
            a logger gap, an implausible jump), 2 = not verified (rows or units that could not be checked)
            or blocked (no file, no range, columns it cannot map, no readings). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import statistics
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
LIMITS_FILE = HERE.parent / "references" / "limits.json"

ALIASES = {
    "unit": ["unit", "unit_id", "shipment", "shipment_id", "logger", "logger_id", "device", "device_id", "sensor",
             "sensor_id", "asset", "container", "storage_unit", "fridge", "freezer", "trailer", "load"],
    "time": ["timestamp", "time", "datetime", "date_time", "recorded_at", "reading_time", "ts", "logged_at", "date"],
    "temperature": ["temperature", "temp", "temp_c", "temperature_c", "temp_f", "temperature_f", "reading",
                    "value", "degrees", "celsius", "fahrenheit"],
}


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


def number(text):
    s = str(text).strip().replace(",", ".").rstrip("CcFf°").strip()
    if s == "":
        raise ValueError("empty")
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    if not d.is_finite():
        raise ValueError(text)
    return d


def parse_time(text, fmt):
    s = str(text).strip()
    if not s:
        raise ValueError("empty")
    if fmt:
        return datetime.datetime.strptime(s, fmt)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.datetime.fromisoformat(s)


def minutes(delta):
    return Decimal(str(delta.total_seconds())) / 60


def fm(m):
    """Minutes for printing: one decimal, no trailing .0."""
    v = m.quantize(Decimal("0.1"))
    return f"{v.normalize():f}" if v == v.to_integral() else f"{v:f}"


def ft(t):
    return t.isoformat(sep=" ", timespec="minutes")


def load_limits():
    try:
        return json.loads(LIMITS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def to_scale(c_value, scale, rate=False):
    if c_value is None:
        return None
    v = Decimal(str(c_value))
    if scale == "F":
        return v * 9 / 5 if rate else v * 9 / 5 + 32
    return v


def read_rows(path, mapping, time_format):
    """Yield (unit, time or None, temp or None, problem or None, label)."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = map_headers(headers, mapping)
    missing = [c for c in ("time", "temperature") if c not in cols]
    if missing:
        return None, headers, missing
    out = []
    for i, row in enumerate(rows, 2):
        if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
            continue
        unit = (row.get(cols["unit"]) or "").strip() if "unit" in cols else path.stem
        unit = unit or "(no unit)"
        label = f"{path.name} row {i}"
        problem, t, temp = None, None, None
        try:
            t = parse_time(row.get(cols["time"]) or "", time_format)
        except ValueError:
            problem = f"unreadable time {(row.get(cols['time']) or '').strip()!r}"
        try:
            temp = number(row.get(cols["temperature"]) or "")
        except ValueError:
            problem = (problem + "; " if problem else "") + \
                f"unreadable temperature {(row.get(cols['temperature']) or '').strip()!r}"
        out.append((unit, t, temp, problem, label))
    return out, headers, []


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="a CSV of logger readings, or a folder of CSVs (one unit per file)")
    p.add_argument("--min", dest="lo", help="lowest allowed temperature (inclusive)")
    p.add_argument("--max", dest="hi", help="highest allowed temperature (inclusive)")
    p.add_argument("--profile", help="a named example range from references/limits.json")
    p.add_argument("--tolerance-minutes", help="total minutes outside the range allowed per unit (default 0)")
    p.add_argument("--max-excursion-minutes", help="longest single excursion allowed")
    p.add_argument("--max-gap-minutes", help="longest step between readings (default 2 x the median interval)")
    p.add_argument("--max-rate", help="fastest plausible change, degrees per minute (default 1.0 C, 1.8 F)")
    p.add_argument("--scale", choices=["C", "F"], default="C", help="scale of the temperatures (default C)")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--time-format", help="strptime format of the times (default ISO 8601)")
    args = p.parse_args()

    src = pathlib.Path(args.source)
    if not src.exists():
        print(f"blocked: {src} does not exist")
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

    limits = load_limits()
    notes = []
    lo = hi = tol = single = None
    if args.profile:
        prof = (limits.get("profiles") or {}).get(args.profile)
        if not prof:
            names = ", ".join(sorted((limits.get("profiles") or {}).keys())) or "none"
            print(f"blocked: no profile {args.profile!r} in references/limits.json (profiles: {names})")
            return 2
        val = prof.get("value", {})
        lo, hi = to_scale(val.get("min_c"), args.scale), to_scale(val.get("max_c"), args.scale)
        tol = Decimal(val["tolerance_minutes"]) if val.get("tolerance_minutes") is not None else None
        single = Decimal(val["max_excursion_minutes"]) if val.get("max_excursion_minutes") is not None else None
        notes.append(f"profile {args.profile} is a made-up example (verified: {str(prof.get('verified')).lower()}); "
                     "use the range from your own plan, specification or contract")
    try:
        if args.lo is not None:
            lo = number(args.lo)
        if args.hi is not None:
            hi = number(args.hi)
        if args.tolerance_minutes is not None:
            tol = number(args.tolerance_minutes)
        if args.max_excursion_minutes is not None:
            single = number(args.max_excursion_minutes)
        gap_limit = number(args.max_gap_minutes) if args.max_gap_minutes is not None else None
        rate = number(args.max_rate) if args.max_rate is not None else None
    except (ValueError, InvalidOperation) as exc:
        print(f"blocked: a limit is not a number ({exc})")
        return 2
    if lo is None and hi is None:
        print("blocked: no allowed range; give --min and/or --max (or --profile) from your HACCP plan, "
              "product specification or contract. The range is not guessed")
        return 2
    if lo is not None and hi is not None and lo > hi:
        print(f"blocked: --min {lo} is above --max {hi}")
        return 2
    defaults = limits.get("defaults") or {}
    if tol is None:
        tol = Decimal(str((defaults.get("tolerance_minutes") or {}).get("value", "0")))
        notes.append("no tolerance given: any time outside the range fails")
    gap_factor = Decimal(str((defaults.get("gap_factor") or {}).get("value", "2")))
    if rate is None:
        rate = to_scale((defaults.get("max_rate_c_per_minute") or {}).get("value", "1.0"), args.scale, rate=True)
        notes.append(f"jump limit {rate.normalize():f} {args.scale}/min is an mstack default (verified: false)")

    files = sorted(src.glob("*.csv")) if src.is_dir() else [src]
    readings = []
    for f in files:
        rows, headers, missing = read_rows(f, mapping, args.time_format)
        if rows is None:
            print(f"blocked: {f.name}: no {' or '.join(missing)} column; columns seen: {', '.join(headers) or 'none'}. "
                  f"Name it with --map {missing[0]}=\"<header>\"")
            return 2
        readings += rows
    if not readings:
        print(f"blocked: no readings found in {src}")
        return 2

    scale = args.scale
    if lo is not None and hi is not None:
        rng = f"{lo.normalize():f} to {hi.normalize():f} {scale}"
    elif hi is not None:
        rng = f"at most {hi.normalize():f} {scale} (no lower limit)"
    else:
        rng = f"at least {lo.normalize():f} {scale} (no upper limit)"
    print(f"range checked: {rng}; tolerance {fm(tol)} min outside per unit"
          + (f"; longest single excursion {fm(single)} min" if single is not None else ""))

    units, order = {}, []
    unverified, fails, warns, info, fine = [], [], [], [], []
    nv_units = set()
    for unit, t, temp, problem, label in readings:
        if unit not in units:
            units[unit] = []
            order.append(unit)
        if problem:
            unverified.append(f"{unit}: {label}: {problem}")
            nv_units.add(unit)
        else:
            units[unit].append((t, temp, label))

    def outside(v):
        return (lo is not None and v < lo) or (hi is not None and v > hi)

    def beyond(v):
        return v - hi if hi is not None and v > hi else (lo - v if lo is not None and v < lo else Decimal(0))

    for unit in order:
        rs = units[unit]
        if len({r[0].tzinfo is None for r in rs}) > 1:
            unverified.append(f"{unit}: timestamps mix with and without a time zone; time outside range not measured")
            continue
        rs.sort(key=lambda r: r[0])
        if len(rs) < 2:
            unverified.append(f"{unit}: only {len(rs)} readable reading(s); time outside range cannot be measured")
            continue
        bad = []
        steps = []
        for (t1, v1, l1), (t2, v2, l2) in zip(rs, rs[1:]):
            d = minutes(t2 - t1)
            if d == 0:
                if v1 != v2:
                    warns.append(f"{unit}: two readings at {ft(t1)} differ ({v1} and {v2})")
                continue
            steps.append((t1, v1, t2, v2, d))
        if not steps:
            unverified.append(f"{unit}: all readings share one time; time outside range cannot be measured")
            continue
        median = Decimal(str(statistics.median([s[4] for s in steps])))
        glimit = gap_limit if gap_limit is not None else median * gap_factor
        gap_spans = []
        for t1, v1, t2, v2, d in steps:
            if d > glimit:
                bad.append(f"logger gap of {fm(d)} min from {ft(t1)} to {ft(t2)} (limit {fm(glimit)} min)")
                gap_spans.append((t1, t2))
            r = abs(v2 - v1) / d
            if r > rate:
                bad.append(f"implausible jump {v1} to {v2} {scale} in {fm(d)} min between {ft(t1)} and {ft(t2)} "
                           f"({r.quantize(Decimal('0.01'))} {scale}/min, limit {rate.normalize():f})")
        # excursions
        excursions, cur = [], None
        for t, v, label in rs:
            if outside(v):
                if cur is None:
                    cur = {"start": t, "peak": v, "dirs": set()}
                cur["dirs"].add("high" if hi is not None and v > hi else "low")
                if beyond(v) > beyond(cur["peak"]):
                    cur["peak"] = v
            elif cur is not None:
                cur["end"], cur["open"] = t, False
                excursions.append(cur)
                cur = None
        if cur is not None:
            cur["end"], cur["open"] = rs[-1][0], True
            excursions.append(cur)
        total = Decimal(0)
        listed = []
        for e in excursions:
            dur = minutes(e["end"] - e["start"])
            total += dur
            spans_gap = any(g1 >= e["start"] and g2 <= e["end"] for g1, g2 in gap_spans)
            desc = (f"{'/'.join(sorted(e['dirs']))} excursion {fm(dur)} min from {ft(e['start'])} to {ft(e['end'])}, "
                    f"peak {e['peak']} {scale}" + ("; includes a logger gap, the true time is not known" if spans_gap else ""))
            if e["open"]:
                bad.append(f"{desc}; still outside the range at the last reading")
            elif single is not None and dur > single:
                bad.append(f"{desc}; longer than the {fm(single)} min allowed for one excursion")
            else:
                listed.append(desc)
        if total > tol:
            bad.append(f"{fm(total)} min outside the range in total, over the {fm(tol)} min tolerance")
            bad += listed
        else:
            info += [f"{unit}: {d} (within tolerance)" for d in listed]
        for b in bad:
            fails.append(f"{unit}: {b}")
        if not bad and unit in nv_units:
            info.append(f"{unit}: the readable rows check out, but the unreadable rows leave this unit not verified")
        elif not bad:
            fine.append(f"{unit}: {len(rs)} readings {ft(rs[0][0])} to {ft(rs[-1][0])}, "
                        f"interval about {fm(median)} min, {fm(total)} min outside the range")

    print(f"checked and fine: {len(fine)} of {len(order)} unit(s), {len(readings)} readings")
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
    for n in notes:
        print(f"note: {n}")
    print("note: checked against the range given, not against any regulation; "
          "not regulatory or food-safety advice; a qualified person decides what happens to the product")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those units are not a pass")
        return 2
    print(f"RESULT pass: {len(order)} unit(s) stayed within the range and tolerance, no gaps or implausible jumps")
    return 0


if __name__ == "__main__":
    sys.exit(main())
