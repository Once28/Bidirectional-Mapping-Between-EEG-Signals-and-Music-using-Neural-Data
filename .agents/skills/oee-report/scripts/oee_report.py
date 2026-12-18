#!/usr/bin/env python3
"""Work out availability, performance, quality and OEE per machine and shift from machine logs. Read-only.

  oee_report.py shifts.csv --downtime downtime.csv
  oee_report.py shifts.csv --downtime downtime.csv --ideal ideal-cycles.json --out oee.csv
  oee_report.py shifts.csv --no-downtime                    the machines really had no stops
  oee_report.py shifts.csv --map machine="Asset" --map total_count="Parts"

Shift log (CSV, one row per machine per shift):
  machine, start, end                 required; start and end as YYYY-MM-DD HH:MM, or times with a date column
                                      (an end time earlier than the start time is read as the next day)
  shift, date                         labels used in the report (shift is also used for the per-shift totals)
  planned_stop_min                    planned stops inside the shift in minutes (breaks, meetings), default 0
  ideal_cycle_s                       ideal seconds per piece; or give --ideal with a per-machine file
  total_count, good_count, reject_count   two of the three are enough
  unplanned_downtime_min              used only when no --downtime file is given

Downtime log (CSV, one row per stop): machine, start, and end or minutes; optional reason, and planned
(yes/no) or category (planned/unplanned). Unplanned stops lower availability; planned stops shorten the
planned production time. A stop that spans two shifts is split between them.

The maths, per shift:
  planned time  = shift length - planned stops (the column and the planned events)
  run time      = planned time - unplanned downtime
  availability  = run time / planned time
  performance   = ideal cycle x total count / run time
  quality       = good count / total count
  OEE           = availability x performance x quality
Per machine and per shift label, the times and counts are summed first, then divided.

FAIL (an impossible value): end not after start, a negative count or stop, good above total, good +
rejects not equal to total, unplanned downtime above planned time, counts with no run time, planned stops
filling the whole shift while counts were made, performance above 100% (plus the tolerance in
references/oee-limits.json), an ideal cycle of zero or less, two shift rows of one machine that overlap,
and two downtime events of one machine that overlap (the overlap is counted once).
NOT VERIFIED: a value the maths needs is missing or unreadable (that figure and the OEE are not given),
or there is no downtime source at all (give --downtime, or --no-downtime if there were no stops).
GAP (listed, does not fail): a time another machine logged a shift and this machine has no record, and
downtime that falls outside every logged shift of its machine. If the machine was meant to run, the log
is incomplete and its OEE covers only the logged time.

Benchmark figures in references/oee-limits.json are printed for comparison only; they never fail a run.
--out writes the per-shift table to a NEW CSV file and refuses to overwrite an existing one.

Exit codes: 0 = pass, 1 = fail, 2 = not verified or blocked (no rows, a column it cannot find, a file it
cannot read). The last line printed is the result.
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
LIMITS_FILE = HERE.parent / "references" / "oee-limits.json"

SHIFT_ALIASES = {
    "machine": ["machine", "machine_id", "asset", "equipment", "line", "workcenter", "work_center", "station"],
    "shift": ["shift", "shift_name", "crew"],
    "date": ["date", "shift_date", "day", "production_date"],
    "start": ["start", "shift_start", "start_time", "from"],
    "end": ["end", "shift_end", "end_time", "to"],
    "planned_stop_min": ["planned_stop_min", "planned_stops_min", "break_min", "breaks_min", "breaks",
                         "planned_downtime_min", "planned_stop"],
    "ideal_cycle_s": ["ideal_cycle_s", "ideal_cycle", "ideal_cycle_time", "ideal_ct", "ideal_cycle_sec",
                      "cycle_time_s"],
    "total_count": ["total_count", "total", "count", "produced", "total_pieces", "output", "pieces"],
    "good_count": ["good_count", "good", "good_pieces", "ok_count"],
    "reject_count": ["reject_count", "rejects", "reject", "scrap", "bad_count", "defects", "nok_count"],
    "unplanned_downtime_min": ["unplanned_downtime_min", "downtime_min", "unplanned_min", "downtime"],
}
DOWN_ALIASES = {
    "machine": SHIFT_ALIASES["machine"],
    "date": SHIFT_ALIASES["date"],
    "start": ["start", "stop_start", "start_time", "from", "down_start"],
    "end": ["end", "stop_end", "end_time", "to", "down_end"],
    "minutes": ["minutes", "duration_min", "duration", "mins"],
    "reason": ["reason", "cause", "code", "description"],
    "planned": ["planned", "is_planned", "category", "type", "kind"],
}
PLANNED_WORDS = {"yes", "y", "true", "1", "planned", "plan", "scheduled"}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def map_headers(headers, aliases, mapping):
    found = {}
    normed = {norm(h): h for h in headers}
    for canon, actual in mapping.items():
        if canon in aliases:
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


def num(text):
    """Decimal, None if empty, ValueError if unreadable."""
    if text is None or str(text).strip() == "":
        return None
    try:
        return Decimal(str(text).strip().replace(",", ""))
    except InvalidOperation:
        raise ValueError(text)


def when(text, day):
    """Return (datetime, time_only). Raises ValueError."""
    s = (text or "").strip()
    if not s:
        raise ValueError("empty")
    if re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", s):
        if not day:
            raise ValueError(f"{s} (a time with no date column)")
        d = datetime.date.fromisoformat(day.strip()[:10])
        return datetime.datetime.combine(d, datetime.time.fromisoformat(s.zfill(5) if len(s) == 4 else s)), True
    return datetime.datetime.fromisoformat(s.replace("T", " ")), False


def span(start_txt, end_txt, day):
    """Start and end datetimes; an end time before a start time (times only) is the next day."""
    start, t1 = when(start_txt, day)
    end, t2 = when(end_txt, day)
    if t1 and t2 and end <= start:
        end += datetime.timedelta(days=1)
    return start, end


def minutes(a, b):
    return Decimal(int((b - a).total_seconds())) / Decimal(60)


def overlap(a0, a1, b0, b1):
    lo, hi = max(a0, b0), min(a1, b1)
    return (lo, hi) if hi > lo else None


def union_minutes(intervals):
    total, cur = Decimal(0), None
    for s, e in sorted(intervals):
        if cur and s <= cur[1]:
            cur[1] = max(cur[1], e)
        else:
            if cur:
                total += minutes(*cur)
            cur = [s, e]
    if cur:
        total += minutes(*cur)
    return total


def pct(x):
    return "-" if x is None else f"{(x * 100).quantize(Decimal('0.1'), ROUND_HALF_UP)}%"


def mins(x):
    return f"{x.quantize(Decimal('0.1'), ROUND_HALF_UP).normalize():f}"


def read_rows(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        return reader.fieldnames or [], list(reader)


def load_ideal(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    table = data.get("machines", data) if isinstance(data, dict) else {}
    out = {}
    for m, v in table.items():
        if isinstance(v, dict):
            v = v.get("ideal_cycle_s", v.get("value"))
        if v is None:
            continue
        out[str(m).strip()] = num(v)
    return out


def load_limits():
    try:
        data = json.loads(LIMITS_FILE.read_text(encoding="utf-8"))
        return {k: (Decimal(str(v["value"])), v) for k, v in data.items() if isinstance(v, dict) and "value" in v}
    except (OSError, ValueError, KeyError, InvalidOperation):
        return {}


class Shift:
    def __init__(self, row_no):
        self.row = row_no
        self.bad, self.nv = [], []
        self.planned = self.run = self.a = self.p = self.q = self.oee = None
        self.total = self.good = self.ideal = None
        self.unplanned_events = []
        self.planned_events = []


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("shifts", help="CSV with one row per machine per shift")
    ap.add_argument("--downtime", help="CSV with one row per stop")
    ap.add_argument("--no-downtime", action="store_true", help="state that there were no stops at all")
    ap.add_argument("--ideal", help="JSON of ideal cycle seconds per machine, e.g. {\"PRESS-1\": 30}")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER",
                    help="name a shift-log column the script missed (repeatable)")
    ap.add_argument("--map-downtime", action="append", default=[], metavar="CANON=HEADER",
                    help="name a downtime-log column the script missed (repeatable)")
    ap.add_argument("--perf-tolerance", help="percentage points above 100%% accepted for performance "
                                             "(default from references/oee-limits.json)")
    ap.add_argument("--out", help="write the per-shift table to this NEW CSV file")
    args = ap.parse_args()

    def parse_map(items, aliases):
        out = {}
        for m in items:
            if "=" not in m:
                raise SystemExit(f"blocked: --map {m!r} is not CANON=HEADER")
            k, v = (x.strip() for x in m.split("=", 1))
            if k not in aliases:
                raise SystemExit(f"blocked: --map {k!r} is not a column name; use one of: {', '.join(aliases)}")
            out[k] = v
        return out

    try:
        smap = parse_map(args.map, SHIFT_ALIASES)
        dmap = parse_map(args.map_downtime, DOWN_ALIASES)
    except SystemExit as exc:
        print(exc)
        return 2

    src = pathlib.Path(args.shifts)
    if not src.is_file():
        print(f"blocked: {src} does not exist or is not a file")
        return 2
    if args.downtime and args.no_downtime:
        print("blocked: give --downtime or --no-downtime, not both")
        return 2
    out_path = pathlib.Path(args.out) if args.out else None
    if out_path and out_path.exists():
        print(f"blocked: {out_path} exists; the report never overwrites a file, pick a new name")
        return 2
    limits = load_limits()
    try:
        tol = Decimal(args.perf_tolerance) if args.perf_tolerance else limits.get("performance_tolerance_points",
                                                                                   (Decimal(0), None))[0]
    except InvalidOperation:
        print(f"blocked: --perf-tolerance {args.perf_tolerance!r} is not a number")
        return 2
    if tol < 0:
        print(f"blocked: --perf-tolerance {tol} is below zero")
        return 2
    perf_max = Decimal(1) + tol / Decimal(100)

    try:
        headers, rows = read_rows(src)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    cols = map_headers(headers, SHIFT_ALIASES, smap)
    need = [c for c in ("machine", "start", "end") if c not in cols]
    if need:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no {', '.join(need)} column found; name it with --map {need[0]}=<header>")
        return 2
    if not ({"total_count", "good_count", "reject_count"} & set(cols)):
        print(f"columns seen: {', '.join(headers)}")
        print("blocked: no count columns found (total, good or reject); name them with --map total_count=<header>")
        return 2
    rows = [(i, r) for i, r in enumerate(rows, 2) if any((v or "").strip() for v in r.values() if isinstance(v, str))]
    if not rows:
        print(f"blocked: no shift rows in {src}")
        return 2

    ideal_file = {}
    if args.ideal:
        try:
            ideal_file = load_ideal(args.ideal)
        except (OSError, ValueError, AttributeError) as exc:
            print(f"blocked: cannot read the ideal cycle file {args.ideal}: {exc}")
            return 2

    fails, unverified, gaps, warns, info = [], [], [], [], []
    print(f"oee report: {len(rows)} shift rows from {src}")
    print(f"downtime: {args.downtime or ('none, stated with --no-downtime' if args.no_downtime else 'not given')}; "
          f"ideal cycles: {args.ideal or 'the column on each row'}; performance accepted up to {pct(perf_max)}")

    # --- read shifts ---
    shifts = []
    for i, r in rows:
        get = lambda c: (r.get(cols[c]) or "").strip() if c in cols else ""
        s = Shift(i)
        s.machine = get("machine") or "?"
        day = get("date")
        s.label = " ".join(x for x in (day or None, get("shift") or None) if x) or f"row {i}"
        s.shift_name = get("shift")
        s.tag = f"{s.machine} {s.label}"
        shifts.append(s)
        if not get("machine"):
            s.nv.append("no machine name")
        try:
            s.start, s.end = span(get("start"), get("end"), day)
        except ValueError as exc:
            s.start = s.end = None
            s.nv.append(f"unreadable start or end time ({exc})")
            continue
        if s.end <= s.start:
            s.bad.append(f"end {s.end:%Y-%m-%d %H:%M} is not after start {s.start:%Y-%m-%d %H:%M}")
            s.start = s.end = None
            continue
        if s.label == f"row {i}":
            s.label = f"{s.start:%Y-%m-%d %H:%M}"
            s.tag = f"{s.machine} {s.label}"
        s.length = minutes(s.start, s.end)
        vals = {}
        for c in ("planned_stop_min", "ideal_cycle_s", "total_count", "good_count", "reject_count",
                  "unplanned_downtime_min"):
            try:
                vals[c] = num(get(c))
            except ValueError as exc:
                vals[c] = None
                s.nv.append(f"unreadable {c} {exc}")
        s.vals = vals
        for c in ("planned_stop_min", "total_count", "good_count", "reject_count", "unplanned_downtime_min"):
            if vals[c] is not None and vals[c] < 0:
                s.bad.append(f"{c} is {vals[c]}, below zero")
                vals[c] = None
        total, good, rej = vals["total_count"], vals["good_count"], vals["reject_count"]
        if total is None and good is not None and rej is not None:
            total = good + rej
        if good is None and total is not None and rej is not None:
            good = total - rej
            if good < 0:
                s.bad.append(f"rejects {rej} are more than the total {total}")
                good = None
        if total is not None and good is not None and good > total:
            s.bad.append(f"good count {good} is more than the total count {total}")
            good = None
        elif None not in (vals["total_count"], vals["good_count"], rej) and good + rej != total:
            s.bad.append(f"good {good} + rejects {rej} = {good + rej}, but the total says {total}")
        s.total, s.good = total, good
        ideal = vals["ideal_cycle_s"]
        if s.machine in ideal_file:
            if ideal is not None and ideal != ideal_file[s.machine]:
                warns.append(f"{s.tag}: ideal cycle {ideal}s on the row, {ideal_file[s.machine]}s in {args.ideal}; "
                             "the row was used")
            ideal = ideal if ideal is not None else ideal_file[s.machine]
        if ideal is not None and ideal <= 0:
            s.bad.append(f"ideal cycle {ideal}s is zero or less")
            ideal = None
        s.ideal = ideal

    # --- overlapping shift rows ---
    by_machine = {}
    for s in shifts:
        if s.start:
            by_machine.setdefault(s.machine, []).append(s)
    for m, lst in by_machine.items():
        lst.sort(key=lambda s: s.start)
        for a, b in zip(lst, lst[1:]):
            if b.start < a.end:
                kind = "duplicate" if (a.start, a.end) == (b.start, b.end) else "overlapping"
                b.bad.append(f"{kind} shift record: rows {a.row} and {b.row} both cover "
                             f"{b.start:%Y-%m-%d %H:%M} to {min(a.end, b.end):%H:%M}")

    # --- downtime ---
    if args.downtime:
        dpath = pathlib.Path(args.downtime)
        try:
            dheaders, drows = read_rows(dpath)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read the downtime file {dpath}: {exc}")
            return 2
        dcols = map_headers(dheaders, DOWN_ALIASES, dmap)
        dneed = [c for c in ("machine", "start") if c not in dcols]
        if dneed or not ({"end", "minutes"} & set(dcols)):
            print(f"downtime columns seen: {', '.join(dheaders) or '(none)'}")
            print("blocked: the downtime file needs machine, start, and end or minutes; name them with --map-downtime")
            return 2
        events = {}
        for i, r in enumerate(drows, 2):
            get = lambda c: (r.get(dcols[c]) or "").strip() if c in dcols else ""
            m = get("machine")
            if not any((v or "").strip() for v in r.values() if isinstance(v, str)):
                continue
            where = f"downtime row {i} ({m or '?'})"
            try:
                if get("end"):
                    st, en = span(get("start"), get("end"), get("date"))
                else:
                    st, _ = when(get("start"), get("date"))
                    dur = num(get("minutes"))
                    if dur is None:
                        raise ValueError("no end and no minutes")
                    if dur <= 0:
                        fails.append(f"{where}: duration {dur} min is zero or less")
                        continue
                    en = st + datetime.timedelta(minutes=float(dur))
            except ValueError as exc:
                unverified.append(f"{where}: unreadable time ({exc}); this stop is not counted")
                continue
            if en <= st:
                fails.append(f"{where}: end {en:%Y-%m-%d %H:%M} is not after start {st:%Y-%m-%d %H:%M}")
                continue
            planned = get("planned").lower() in PLANNED_WORDS
            events.setdefault(m, []).append((st, en, planned, i, get("reason")))
        for m, evs in events.items():
            evs.sort()
            for a, b in zip(evs, evs[1:]):
                if b[0] < a[1]:
                    fails.append(f"{m}: downtime rows {a[3]} and {b[3]} overlap from {b[0]:%Y-%m-%d %H:%M} to "
                                 f"{min(a[1], b[1]):%H:%M}; the overlap is counted once")
            for st, en, planned, i, reason in evs:
                inside = Decimal(0)
                for s in by_machine.get(m, []):
                    ov = overlap(st, en, s.start, s.end)
                    if ov:
                        (s.planned_events if planned else s.unplanned_events).append(ov)
                        inside += minutes(*ov)
                outside = minutes(st, en) - inside
                if outside > 0:
                    gaps.append(f"{m}: downtime row {i} has {mins(outside)} min outside every logged shift of {m} "
                                f"({st:%Y-%m-%d %H:%M} to {en:%Y-%m-%d %H:%M}); that part is not counted")

    # --- per shift maths ---
    for s in shifts:
        if not s.start or not hasattr(s, "vals"):
            continue
        v = s.vals
        stop = (v["planned_stop_min"] or Decimal(0)) + union_minutes(s.planned_events)
        s.planned = s.length - stop
        if args.downtime:
            down = union_minutes(s.unplanned_events)
            col = v["unplanned_downtime_min"]
            if col is not None and abs(col - down) > 1:
                warns.append(f"{s.tag}: the row says {col} min unplanned downtime, the downtime file gives "
                             f"{mins(down)}; the file was used")
        elif v["unplanned_downtime_min"] is not None:
            down = v["unplanned_downtime_min"]
        elif args.no_downtime:
            down = Decimal(0)
        else:
            down = None
            s.nv.append("no unplanned downtime given (no --downtime file, no downtime column)")
        s.down = down
        if s.planned <= 0:
            if s.total:
                s.bad.append(f"planned stops of {mins(stop)} min fill the {mins(s.length)} min shift, "
                             f"yet {s.total} pieces were counted")
            else:
                info.append(f"{s.tag}: planned stops fill the shift; not scheduled, left out of the totals")
            s.planned = None
            continue
        if down is None:
            continue
        s.run = s.planned - down
        if s.run < 0:
            s.bad.append(f"unplanned downtime {mins(down)} min is more than the planned time {mins(s.planned)} min")
            s.run = None
            continue
        s.a = s.run / s.planned
        if s.total is None:
            s.nv.append("no total count, so performance and quality are not worked out")
        elif s.run == 0:
            if s.total > 0:
                s.bad.append(f"{s.total} pieces counted with no run time")
        elif s.ideal is None:
            s.nv.append("no ideal cycle time, so performance and OEE are not worked out")
        else:
            s.p = s.ideal * s.total / (s.run * 60)
            if s.p > perf_max:
                s.bad.append(f"performance {pct(s.p)}: {s.total} pieces at {s.ideal}s ideal need "
                             f"{mins(s.ideal * s.total / 60)} min, but the run time is {mins(s.run)} min; "
                             "the count or the ideal cycle is wrong")
        if s.total is not None and s.total > 0 and s.good is not None:
            s.q = s.good / s.total
        elif s.total is not None and s.good is None and not any("good" in b for b in s.bad):
            s.nv.append("no good or reject count, so quality is not worked out")
        if None not in (s.a, s.p, s.q) and not s.bad:
            s.oee = s.a * s.p * s.q
        elif s.p == 0 and s.a is not None and not s.bad:
            s.oee = Decimal(0)  # no pieces in run time: OEE is 0 whatever the quality

    # --- log gaps: a time another machine logged and this one did not ---
    windows = {}
    for s in shifts:
        if s.start:
            windows.setdefault((s.start, s.end), s.label)
    for m, lst in by_machine.items():
        for (ws, we), label in sorted(windows.items()):
            if not any(overlap(ws, we, s.start, s.end) for s in lst):
                gaps.append(f"{m}: no record for {label} ({ws:%Y-%m-%d %H:%M} to {we:%Y-%m-%d %H:%M}), "
                            "which other machines logged")

    # --- report ---
    print("\nper machine and shift: planned min, downtime min, run min, availability, performance, quality, OEE")
    for s in shifts:
        if s.planned is None:
            continue
        print(f"  {s.tag}: planned {mins(s.planned)}, down {'-' if s.down is None else mins(s.down)}, "
              f"run {'-' if s.run is None else mins(s.run)}, A {pct(s.a)}, P {pct(s.p)}, Q {pct(s.q)}, "
              f"OEE {pct(s.oee)}")

    def roll(group, name):
        ok = [s for s in group if s.planned is not None]
        if not ok:
            return
        if any(s.oee is None or s.bad for s in ok):
            print(f"  {name}: not worked out, {sum(1 for s in ok if s.oee is None or s.bad)} of its {len(ok)} "
                  "shift(s) have a failed or missing figure")
            return
        planned = sum(s.planned for s in ok)
        run = sum(s.run for s in ok)
        a = run / planned
        p = sum(s.ideal * s.total for s in ok) / (run * 60) if run else None
        tot = sum(s.total for s in ok)
        q = sum(s.good for s in ok) / tot if tot else None
        oee = Decimal(0) if p == 0 else (a * p * q if None not in (p, q) else None)
        print(f"  {name}: {len(ok)} shift(s), planned {mins(planned)} min, run {mins(run)} min, A {pct(a)}, "
              f"P {pct(p)}, Q {pct(q)}, OEE {pct(oee)}")
        return oee

    print("\nper machine (times and counts summed, then divided):")
    machine_oee = {}
    for m in sorted({s.machine for s in shifts}):
        machine_oee[m] = roll([s for s in shifts if s.machine == m], m)
    names = sorted({s.shift_name for s in shifts if s.shift_name})
    if names:
        print("\nper shift, all machines:")
        for n in names:
            roll([s for s in shifts if s.shift_name == n], f"shift {n}")
    wc = limits.get("world_class_oee")
    if wc and any(o is not None for o in machine_oee.values()):
        info.append(f"benchmark for comparison only: the often-quoted {wc[0]}% OEE (unverified, see "
                    "references/oee-limits.json); it does not fail the run")

    for s in shifts:
        for b in s.bad:
            fails.append(f"{s.tag} (row {s.row}): {b}")
        for n in s.nv:
            unverified.append(f"{s.tag} (row {s.row}): {n}")
    clean = sum(1 for s in shifts if not s.bad and not s.nv and s.oee is not None)
    print(f"\nchecked and complete: {clean} of {len(shifts)} shift rows")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in gaps:
        print(f"GAP {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")

    if out_path:
        try:
            with open(out_path, "x", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["machine", "shift", "planned_min", "downtime_min", "run_min", "availability",
                            "performance", "quality", "oee", "problems"])
                for s in shifts:
                    w.writerow([s.machine, s.label, s.planned and mins(s.planned),
                                "" if getattr(s, "down", None) is None else mins(s.down),
                                "" if s.run is None else mins(s.run), pct(s.a), pct(s.p), pct(s.q), pct(s.oee),
                                "; ".join(s.bad + s.nv)])
            print(f"wrote {out_path}")
        except FileExistsError:
            print(f"blocked: {out_path} exists; the report never overwrites a file")
            return 2
        except OSError as exc:
            print(f"NOT VERIFIED could not write {out_path}: {exc}")
            unverified.append(f"could not write {out_path}")

    gap_note = f", {len(gaps)} log gap(s) listed" if gaps else ""
    if fails:
        print(f"RESULT fail: {len(fails)} impossible or inconsistent value(s)"
              + (f", {len(unverified)} not verified" if unverified else "") + gap_note)
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be worked out" + gap_note)
        return 2
    print(f"RESULT pass: {clean} of {len(shifts)} shift rows have a full OEE, no impossible values{gap_note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
