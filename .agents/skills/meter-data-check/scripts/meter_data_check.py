#!/usr/bin/env python3
"""Check interval meter data (timestamp, meter id, kWh per interval or a cumulative register reading). Read-only.

  meter_data_check.py intervals.csv                       one row per meter per interval
  meter_data_check.py a.csv b.csv --interval 30           several files, 30-minute data
  meter_data_check.py reads.csv --spike-multiple 8 --max-kwh 40 --allow-negative
  meter_data_check.py reads.csv --map timestamp="Read Time" --map kwh="Usage" --out findings.csv

What it checks, per meter (rows are sorted by time per meter; file order does not matter):
  duplicates   two rows for the same meter and timestamp (same value or a conflicting one)
  gaps         a step between timestamps larger than the interval; the missing intervals are named
  overlaps     a step smaller than the interval, or with an end column, an interval that starts before
               the previous one ends; with an end column, an interval whose length is not the interval
  values       an empty value (missing), a negative kWh (unless --allow-negative), a value above
               --max-kwh, a negative register reading
  spikes       a kWh value above --spike-multiple times the meter's median kWh
               (default from references/thresholds.json); with only a register, the step between
               consecutive readings is used as the interval kWh
  register     a cumulative reading that goes down; with --rollover N, a drop from the top of the range
               to near zero (band in references/thresholds.json) reads as a wrap at N and is a warning
The interval is --interval minutes, or the most common step per meter when it is not given.

Not verified (the check could not run): a timestamp or value it cannot read, a meter with too few rows
to find its interval, a meter whose steps have no clear common interval, a meter whose median kWh is
zero or below (no spike check), timestamps with and without a UTC offset mixed in one meter.
With no --max-kwh the upper limit is not checked and the output says so.

Timestamps are ISO 8601 (2026-11-01T00:30, 2026-11-01 00:30, with or without +05:30 or Z) unless
--date-format is given. Timestamps with an offset are compared in UTC. Naive local timestamps around a
clock change show up as duplicates or gaps; give offsets or UTC to avoid that.
Columns are found by common names; --map canonical=header (repeatable) names a column it missed.
Canonical names: timestamp end meter kwh reading.

--out writes every finding to a NEW CSV file; it refuses to overwrite an existing file.

Exit codes: 0 = pass, 1 = fail (a duplicate, gap, overlap, missing, negative or too large value,
            a spike, a register that went down), 2 = not verified (a check could not run) or blocked
            (no file, no rows, columns it cannot map). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import math
import pathlib
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
THRESHOLDS = HERE.parent / "references" / "thresholds.json"

ALIASES = {
    "timestamp": ["timestamp", "time", "datetime", "date_time", "interval_start", "start", "start_time",
                  "read_time", "reading_time", "interval_time", "ts", "period_start"],
    "end": ["end", "end_time", "interval_end", "period_end"],
    "meter": ["meter", "meter_id", "meterid", "mpan", "mprn", "nmi", "esiid", "device_id", "meter_number",
              "meter_no", "service_point", "channel_id"],
    "kwh": ["kwh", "consumption", "usage", "energy", "kwh_delivered", "import_kwh", "value", "interval_kwh",
            "quantity"],
    "reading": ["reading", "register", "register_reading", "cumulative", "cumulative_kwh", "meter_reading",
                "read", "index", "register_kwh"],
}
SHOW_DEFAULT = 20


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def load_thresholds():
    try:
        data = json.loads(THRESHOLDS.read_text(encoding="utf-8"))
        return data
    except (OSError, ValueError):
        return {}


def number(text):
    """None if empty, Decimal if readable, raise ValueError otherwise."""
    if text is None:
        return None
    s = str(text).strip().replace(",", "")
    if s == "":
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    if not d.is_finite():
        raise ValueError(text)
    return d


def parse_ts(text, fmt):
    s = str(text or "").strip()
    if not s:
        raise ValueError("empty")
    if fmt:
        return datetime.datetime.strptime(s, fmt)
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    return datetime.datetime.fromisoformat(s)


def to_cmp(ts):
    """Comparable value: aware times in UTC without tzinfo; naive times as they are."""
    if ts.tzinfo is not None:
        return ts.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return ts


def show_ts(ts):
    return ts.isoformat(sep="T", timespec="minutes") if ts.second == 0 else ts.isoformat(sep="T")


def fmt_min(td):
    m = td.total_seconds() / 60
    return f"{int(m)} min" if m == int(m) else f"{m:g} min"


def map_headers(headers, mapping):
    found = {}
    normed = {norm(h): h for h in headers}
    for canon, header in mapping.items():
        if header not in headers:
            return None, f"--map {canon}={header!r}: no such column"
        found[canon] = header
    for canon, names in ALIASES.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    return found, None


class Report:
    def __init__(self, show):
        self.fails, self.unverified, self.warns, self.notes = [], [], [], []
        self.show = show
        self.shown = Counter()
        self.rows = []

    def add(self, kind, meter, check, text):
        bucket = {"FAIL": self.fails, "NOT VERIFIED": self.unverified, "WARN": self.warns}[kind]
        bucket.append((meter, check, text))
        self.rows.append({"level": kind.lower(), "meter": meter, "check": check, "detail": text})
        key = (kind, meter, check)
        self.shown[key] += 1
        if self.shown[key] <= self.show:
            print(f"{kind} {meter} {check}: {text}")
        elif self.shown[key] == self.show + 1:
            print(f"{kind} {meter} {check}: more of these not shown (--show {self.show}); use --out for all")


def median(values):
    s = sorted(values)
    n = len(s)
    if n == 0:
        return None
    mid = n // 2
    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2


def check_meter(meter, rows, args, rep, interval_given, spike_multiple, min_share):
    """rows: list of dicts with row, src, ts, end, kwh, reading (parsed); bad rows already removed."""
    tz_kinds = {r["ts"].tzinfo is not None for r in rows}
    if len(tz_kinds) > 1:
        rep.add("NOT VERIFIED", meter, "timestamps",
                "some timestamps have a UTC offset and some do not; gaps, overlaps and order not checked")
        time_ok = False
    else:
        time_ok = True
    for r in rows:
        r["key"] = to_cmp(r["ts"]) if time_ok else r["ts"].replace(tzinfo=None)
        r["endkey"] = (to_cmp(r["end"]) if r["end"] is not None and time_ok else None)
    rows.sort(key=lambda r: (r["key"], r["row"]))

    # duplicates
    groups = defaultdict(list)
    for r in rows:
        groups[r["key"]].append(r)
    uniq, dups = [], []
    for key in sorted(groups):
        g = groups[key]
        uniq.append(g[0])
        if len(g) > 1:
            vals = [str(x["kwh"] if x["kwh"] is not None else x["reading"]) for x in g]
            kind = "same value" if len(set(vals)) == 1 else "conflicting values"
            where = ", ".join(f"row {x['row']} ({v})" for x, v in zip(g, vals))
            dups.append(f"{show_ts(g[0]['ts'])} appears {len(g)} times, {kind}: {where}")

    # interval
    steps = [b["key"] - a["key"] for a, b in zip(uniq, uniq[1:])]
    interval, how = None, ""
    if interval_given:
        interval, how = interval_given, "given"
    elif len(steps) == 0:
        rep.add("NOT VERIFIED", meter, "interval", f"only {len(uniq)} distinct timestamp(s); cannot find the "
                                                   "interval, so gaps and overlaps not checked (give --interval)")
    else:
        common, n = Counter(steps).most_common(1)[0]
        if n / len(steps) < min_share:
            rep.add("NOT VERIFIED", meter, "interval",
                    f"no clear interval: the most common step {fmt_min(common)} is {n} of {len(steps)} steps; "
                    "gaps and overlaps not checked (give --interval)")
        else:
            interval, how = common, "most common step"

    first, last = uniq[0], uniq[-1]
    if interval and time_ok:
        span = last["key"] - first["key"]
        expected = int(span / interval) + 1
        print(f"meter {meter}: {len(rows)} rows, {show_ts(first['ts'])} to {show_ts(last['ts'])}, "
              f"interval {fmt_min(interval)} ({how}), {len(uniq)} of {expected} intervals present")
    else:
        print(f"meter {meter}: {len(rows)} rows, {show_ts(first['ts'])} to {show_ts(last['ts'])}")

    for text in dups:
        rep.add("FAIL", meter, "duplicate", text)

    has_end = any(r["endkey"] is not None for r in uniq)
    if interval and time_ok:
        for a, b in zip(uniq, uniq[1:]):
            step = b["key"] - a["key"]
            if has_end and a["endkey"] is not None:
                if b["key"] < a["endkey"]:
                    rep.add("FAIL", meter, "overlap", f"row {b['row']} starts {show_ts(b['ts'])}, before the "
                                                      f"previous interval (row {a['row']}) ends {show_ts(a['end'])}")
                    continue
                if b["key"] > a["endkey"]:
                    missing = (b["key"] - a["endkey"]) / interval
                    rep.add("FAIL", meter, "gap", f"nothing from {show_ts(a['end'])} to {show_ts(b['ts'])} "
                                                  f"(rows {a['row']} and {b['row']}), about {missing:g} interval(s)")
                continue
            if step < interval:
                rep.add("FAIL", meter, "overlap", f"row {b['row']} at {show_ts(b['ts'])} is {fmt_min(step)} after "
                                                  f"row {a['row']} at {show_ts(a['ts'])}; the interval is "
                                                  f"{fmt_min(interval)}")
            elif step > interval:
                ratio = step / interval
                if ratio == int(ratio):
                    n = int(ratio) - 1
                    names = [show_ts(a["ts"] + interval * i) for i in range(1, min(n, 3) + 1)]
                    more = f" and {n - 3} more" if n > 3 else ""
                    rep.add("FAIL", meter, "gap", f"{n} interval(s) missing between {show_ts(a['ts'])} and "
                                                  f"{show_ts(b['ts'])}: {', '.join(names)}{more}")
                else:
                    rep.add("FAIL", meter, "gap", f"{fmt_min(step)} between {show_ts(a['ts'])} and "
                                                  f"{show_ts(b['ts'])} (rows {a['row']}, {b['row']}), off the "
                                                  f"{fmt_min(interval)} grid")
        if has_end:
            for r in uniq:
                if r["endkey"] is not None and r["endkey"] - r["key"] != interval:
                    rep.add("FAIL", meter, "length", f"row {r['row']} runs {show_ts(r['ts'])} to {show_ts(r['end'])}"
                                                     f" ({fmt_min(r['endkey'] - r['key'])}), not {fmt_min(interval)}")

    # values
    for r in rows:
        if r["kwh_missing"]:
            rep.add("FAIL", meter, "missing value", f"row {r['row']} at {show_ts(r['ts'])} has no kWh value")
        if r["reading_missing"] and not args.has_kwh:
            rep.add("FAIL", meter, "missing value", f"row {r['row']} at {show_ts(r['ts'])} has no register reading")
        k = r["kwh"]
        if k is not None:
            if k < 0 and not args.allow_negative:
                rep.add("FAIL", meter, "negative", f"row {r['row']} at {show_ts(r['ts'])}: {k} kWh "
                                                   "(use --allow-negative only for export or net channels)")
            if args.max_kwh is not None and k > args.max_kwh:
                rep.add("FAIL", meter, "too large", f"row {r['row']} at {show_ts(r['ts'])}: {k} kWh is above "
                                                    f"--max-kwh {args.max_kwh}")
        if r["reading"] is not None and r["reading"] < 0:
            rep.add("FAIL", meter, "negative", f"row {r['row']} at {show_ts(r['ts'])}: register reading {r['reading']}")

    # register never goes down
    reads = [r for r in uniq if r["reading"] is not None]
    deltas = []
    for a, b in zip(reads, reads[1:]):
        d = b["reading"] - a["reading"]
        if d < 0:
            band = args.rollover * args.rollover_band if args.rollover is not None else None
            if band is not None and a["reading"] >= args.rollover - band and 0 <= b["reading"] < band:
                wrapped = d + args.rollover
                rep.add("WARN", meter, "rollover", f"row {b['row']} at {show_ts(b['ts'])}: {b['reading']} after "
                                                   f"{a['reading']}, read as a wrap at {args.rollover} "
                                                   f"(+{wrapped}); confirm the meter's register size")
                deltas.append((b, wrapped))
            else:
                rep.add("FAIL", meter, "register went down", f"row {b['row']} at {show_ts(b['ts'])}: {b['reading']}"
                                                             f" after {a['reading']} at row {a['row']} ({d})")
        else:
            contiguous = interval is None or not time_ok or (b["key"] - a["key"] == interval)
            if contiguous:
                deltas.append((b, d))

    # spikes
    if args.has_kwh:
        series = [(r, r["kwh"]) for r in uniq if r["kwh"] is not None]
        what = "kWh"
    else:
        series = deltas
        what = "kWh (step between register readings)"
    vals = [v for _, v in series]
    if len(vals) < 3:
        rep.add("NOT VERIFIED", meter, "spikes", f"only {len(vals)} value(s); too few for a median")
    else:
        med = median(vals)
        if med <= 0:
            rep.add("NOT VERIFIED", meter, "spikes", f"median {what} is {med}; a multiple of it means nothing, "
                                                     "spikes not checked (use --max-kwh for a fixed limit)")
        else:
            limit = med * spike_multiple
            for r, v in series:
                if v > limit:
                    level = "WARN" if args.spike_warn else "FAIL"
                    rep.add(level, meter, "spike", f"row {r['row']} at {show_ts(r['ts'])}: {v} {what} is "
                                                   f"{(v / med).quantize(Decimal('0.1'))}x the median {med} "
                                                   f"(limit {spike_multiple}x)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", type=pathlib.Path, help="CSV files of interval data")
    ap.add_argument("--interval", type=float, help="interval length in minutes (default: most common step per meter)")
    ap.add_argument("--spike-multiple", help="flag kWh above this multiple of the meter median "
                                             "(default from references/thresholds.json)")
    ap.add_argument("--spike-warn", action="store_true", help="report spikes as warnings instead of failures")
    ap.add_argument("--max-kwh", help="largest possible kWh in one interval for these meters")
    ap.add_argument("--allow-negative", action="store_true", help="negative kWh is allowed (export or net channels)")
    ap.add_argument("--rollover", help="register wraps at this value (for example 100000 for a 5-digit register)")
    ap.add_argument("--date-format", help="strptime format for the timestamps, for example %%d/%%m/%%Y %%H:%%M")
    ap.add_argument("--map", action="append", default=[], help="canonical=header, for a column the script missed")
    ap.add_argument("--show", type=int, default=SHOW_DEFAULT, help="lines shown per meter and check (default 20)")
    ap.add_argument("--out", type=pathlib.Path, help="write every finding to this NEW CSV file")
    args = ap.parse_args()

    th = load_thresholds()
    for path in args.files:
        if not path.exists():
            print(f"blocked: {path} does not exist")
            return 2
        if path.is_dir():
            print(f"blocked: {path} is a folder; give the CSV files")
            return 2
    if args.out and args.out.exists():
        print(f"blocked: --out {args.out} exists; this script does not overwrite files, give a new name")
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
        multiple_text = args.spike_multiple or str(th.get("spike_multiple", {}).get("value", "10"))
        spike_multiple = Decimal(multiple_text)
        args.max_kwh = Decimal(args.max_kwh) if args.max_kwh is not None else None
        args.rollover = Decimal(args.rollover) if args.rollover is not None else None
    except InvalidOperation:
        print("blocked: --spike-multiple, --max-kwh and --rollover take numbers")
        return 2
    if any(v is not None and not v.is_finite() for v in (spike_multiple, args.max_kwh, args.rollover)) or (
            args.interval is not None and not math.isfinite(args.interval)):
        print("blocked: --spike-multiple, --max-kwh, --rollover and --interval take finite numbers")
        return 2
    if spike_multiple <= 1:
        print("blocked: --spike-multiple must be above 1")
        return 2
    min_share = Decimal(str(th.get("interval_min_share", {}).get("value", "0.5")))
    args.rollover_band = Decimal(str(th.get("rollover_band", {}).get("value", "0.1")))
    interval_given = datetime.timedelta(minutes=args.interval) if args.interval else None
    if args.interval is not None and args.interval <= 0:
        print("blocked: --interval must be above 0 minutes")
        return 2

    rep = Report(args.show)
    meters = defaultdict(list)
    total = 0
    kinds = set()
    for path in args.files:
        try:
            with open(path, newline="", encoding="utf-8-sig") as fh:
                reader = csv.DictReader(fh)
                headers = reader.fieldnames or []
                cols, err = map_headers(headers, mapping)
                if err:
                    print(f"blocked: {path.name}: {err}; columns seen: {', '.join(headers)}")
                    return 2
                if "timestamp" not in cols:
                    print(f"blocked: {path.name}: no timestamp column found; columns seen: {', '.join(headers)}; "
                          "name it with --map timestamp=<header>")
                    return 2
                if "kwh" not in cols and "reading" not in cols:
                    print(f"blocked: {path.name}: no kWh or register column found; columns seen: "
                          f"{', '.join(headers)}; name one with --map kwh=<header> or --map reading=<header>")
                    return 2
                kinds |= {k for k in ("kwh", "reading") if k in cols}
                for i, raw in enumerate(reader, start=2):
                    total += 1
                    meter = (raw.get(cols["meter"]) or "").strip() if "meter" in cols else "(one meter)"
                    if not meter:
                        meter = "(no meter id)"
                    rec = {"row": f"{path.name}:{i}" if len(args.files) > 1 else i, "end": None,
                           "kwh": None, "reading": None, "kwh_missing": False, "reading_missing": False}
                    label = rec["row"]
                    try:
                        rec["ts"] = parse_ts(raw.get(cols["timestamp"]), args.date_format)
                        if "end" in cols and (raw.get(cols["end"]) or "").strip():
                            rec["end"] = parse_ts(raw.get(cols["end"]), args.date_format)
                    except ValueError:
                        rep.add("NOT VERIFIED", meter, "timestamp", f"row {label}: cannot read "
                                f"{raw.get(cols['timestamp'])!r}; row left out of the checks")
                        continue
                    for canon in ("kwh", "reading"):
                        if canon not in cols:
                            continue
                        try:
                            v = number(raw.get(cols[canon]))
                        except ValueError:
                            rep.add("NOT VERIFIED", meter, "value", f"row {label}: unreadable {canon} "
                                    f"{raw.get(cols[canon])!r}; kept for the time checks, left out of the "
                                    "value checks")
                            continue
                        rec[canon] = v
                        rec[canon + "_missing"] = v is None
                    meters[meter].append(rec)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read {path}: {exc}")
            return 2
    if total == 0:
        print("blocked: no data rows found in " + ", ".join(str(p) for p in args.files))
        return 2
    args.has_kwh = "kwh" in kinds

    print(f"checked {total} rows, {len(meters)} meter(s), from {', '.join(p.name for p in args.files)}")
    print(f"values: {'kWh per interval' if args.has_kwh else 'register readings only'}"
          f"{' and register readings' if args.has_kwh and 'reading' in kinds else ''}; spike limit "
          f"{spike_multiple}x the meter median"
          + ("" if args.spike_multiple else " (from references/thresholds.json, an mstack default, unverified)"))
    if args.max_kwh is None:
        print("NOTE upper limit not checked: no --max-kwh given")
    for meter in sorted(meters):
        if meters[meter]:
            check_meter(meter, meters[meter], args, rep, interval_given, spike_multiple, min_share)

    if args.out:
        try:
            with open(args.out, "x", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=["level", "meter", "check", "detail"])
                w.writeheader()
                w.writerows(rep.rows)
            print(f"findings written to {args.out} ({len(rep.rows)} rows)")
        except FileExistsError:
            print(f"blocked: --out {args.out} exists; not overwritten")
            return 2
        except OSError as exc:
            print(f"blocked: cannot write {args.out}: {exc}")
            return 2

    print(f"summary: {len(rep.fails)} failure(s), {len(rep.unverified)} not verified, {len(rep.warns)} warning(s)")
    if rep.fails:
        kinds_failed = Counter(c for _, c, _ in rep.fails)
        what = ", ".join(f"{n} {k}" for k, n in sorted(kinds_failed.items()))
        extra = f", {len(rep.unverified)} not verified" if rep.unverified else ""
        print(f"RESULT fail: {what}{extra}")
        return 1
    if rep.unverified:
        print(f"RESULT not verified: {len(rep.unverified)} check(s) could not run; see NOT VERIFIED lines")
        return 2
    warned = f"; {len(rep.warns)} warning(s) listed" if rep.warns else ""
    print(f"RESULT pass: {len(meters)} meter(s), no duplicates, gaps, overlaps, bad values, failing spikes or "
          f"falling registers{warned}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
