#!/usr/bin/env python3
"""Check stability results against specification, trend each attribute to the proposed shelf life, and list
time points missing from the protocol. Read-only; writes nothing.

  stability_trend.py results.csv --spec spec.json --shelf-life 24
  stability_trend.py results.csv --spec spec.csv --shelf-life 36 --protocol protocol.json
  stability_trend.py results.csv --spec spec.json --shelf-life 24 --long-term "25C/60%RH"
  stability_trend.py results.csv --spec spec.json --shelf-life 24 --map month="Pull (M)" --map result="Value"

Results file: a CSV with one row per result. Columns (found by common names, or named with --map):
  batch (optional)  condition  month (time point: 0, 3, T6, 12M, "18 months")  attribute  result
  lower / upper (optional: limits per row, used when the spec file has none for that attribute)

Spec file: JSON {"attributes": {"Assay": {"lower": "95.0", "upper": "105.0", "unit": "%"}}} or a CSV with
columns attribute, lower, upper. A limit may be one-sided (leave the other empty).

Protocol file (optional): JSON {"conditions": {"25C/60%RH": {"months": [0, 3, 6, 9, 12], "long_term": true},
"40C/75%RH": {"months": [0, 3, 6]}}}. references/example-protocol.json shows the format.

What it checks:
  spec      every readable result lies within its lower and upper limit (an out-of-specification result
            fails). A result written "<0.05" counts as inside an upper limit of 0.05 or more, is not verified
            against a lower limit (it could be anything below 0.05), and is left out of the trend fit.
  trend     for each batch and attribute at the long-term condition(s), a least-squares straight line of result
            against month; if the line reaches a limit before --shelf-life, that fails and the month is printed.
            Fewer than --min-points time points: that series is not verified. Long-term conditions come from
            --long-term, else the protocol's "long_term": true, else the condition with the latest time point.
  protocol  for each protocol condition and batch, every protocol time point up to the latest month tested at
            that condition has a result for every attribute tested there (a missed pull fails). Time points
            tested but not in the protocol are warnings.
  not verified  a result that is not a number, an attribute with no limit, a series too short to trend.

The trend uses the fitted line, not the one-sided 95% confidence bound that ICH Q1E describes for shelf-life
estimation, and does not test batch poolability. It is a screening check on the user's own data against the
user's own limits, not regulatory advice; a qualified person signs off the shelf life.

Exit codes: 0 = pass, 1 = fail (out of specification, a trend crossing a limit before the shelf life, a missed
            protocol time point), 2 = not verified, or blocked (no file, no rows, columns it cannot map, no
            limits, no --shelf-life). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
SETTINGS = HERE.parent / "references" / "trend-settings.json"

ALIASES = {
    "batch": ["batch", "lot", "batch_no", "batch_number", "lot_no", "lot_number"],
    "condition": ["condition", "storage_condition", "storage", "study_condition", "cond"],
    "month": ["month", "months", "time_point", "timepoint", "time", "pull", "interval", "tp"],
    "attribute": ["attribute", "test", "parameter", "analyte", "quality_attribute", "test_name"],
    "result": ["result", "value", "reported_result", "measured", "result_value"],
    "lower": ["lower", "lower_limit", "spec_min", "lsl", "min", "nlt", "low"],
    "upper": ["upper", "upper_limit", "spec_max", "usl", "max", "nmt", "high"],
}
REQUIRED = ["condition", "month", "attribute", "result"]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def num(text):
    """Decimal from text; None if empty; ValueError if not a number."""
    if text is None:
        return None
    s = str(text).strip().replace(",", "")
    if s == "":
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(s)


def month_of(text):
    m = re.search(r"\d+(?:\.\d+)?", str(text or ""))
    if not m:
        raise ValueError(str(text))
    return Decimal(m.group(0))


def fmt(d):
    d = Decimal(d)
    return format(d.normalize(), "f") if d == d.to_integral() else format(d, "f")


def load_settings():
    try:
        data = json.loads(SETTINGS.read_text())
        return data, int(data["min_points"]["value"])
    except (OSError, ValueError, KeyError, TypeError):
        return {}, 3


def load_spec(path):
    """Return {attribute: (lower, upper)} from a JSON or CSV spec file."""
    out = {}
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("attributes", data) if isinstance(data, dict) else {}
        for name, lim in items.items():
            if isinstance(lim, dict):
                out[name.strip()] = (num(lim.get("lower")), num(lim.get("upper")))
    else:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            cols = {norm(h): h for h in reader.fieldnames or []}
            a = next((cols[k] for k in ALIASES["attribute"] + ["name"] if k in cols), None)
            lo = next((cols[k] for k in ALIASES["lower"] if k in cols), None)
            hi = next((cols[k] for k in ALIASES["upper"] if k in cols), None)
            if not a:
                raise ValueError("spec CSV has no attribute column")
            for row in reader:
                out[row[a].strip()] = (num(row.get(lo)) if lo else None, num(row.get(hi)) if hi else None)
    return out


def fit(points):
    """Least-squares line through (x, y) floats; returns slope, intercept."""
    n = len(points)
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    sxx = sum((x - mx) ** 2 for x, _ in points)
    sxy = sum((x - mx) * (y - my) for x, y in points)
    slope = sxy / sxx if sxx else 0.0
    return slope, my - slope * mx


def crossing(slope, intercept, lower, upper, end):
    """First month in [0, end) at which the line reaches a limit, with the limit name; else None."""
    hits = []
    for name, lim in (("lower", lower), ("upper", upper)):
        if lim is None:
            continue
        lim = float(lim)
        if intercept == lim or (name == "lower" and intercept < lim) or (name == "upper" and intercept > lim):
            hits.append((0.0, name, lim))
        elif slope:
            t = (lim - intercept) / slope
            if 0 <= t < end:
                hits.append((t, name, lim))
    return min(hits) if hits else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", type=pathlib.Path, help="CSV of stability results, one row per result")
    ap.add_argument("--spec", type=pathlib.Path, help="JSON or CSV of limits per attribute")
    ap.add_argument("--shelf-life", type=str, help="proposed shelf life in months")
    ap.add_argument("--protocol", type=pathlib.Path, help="JSON of time points per condition")
    ap.add_argument("--long-term", action="append", default=[], help="condition to trend (repeatable)")
    ap.add_argument("--min-points", type=int, help="time points needed for a trend (default from references)")
    ap.add_argument("--map", action="append", default=[], help="canonical=header for a column it missed")
    args = ap.parse_args()

    settings, min_points = load_settings()
    if args.min_points:
        min_points = args.min_points
    print("stability-trend: checks results against limits, a least-squares trend to the shelf life, and the protocol")
    print("rule set: ICH Q1A(R2) and Q1E (2003) style, see references/trend-settings.json (verified: false)")

    if not args.results.is_file():
        print(f"blocked: results file {args.results} not found")
        return 2
    if not args.shelf_life:
        print("blocked: give the proposed shelf life in months with --shelf-life")
        return 2
    try:
        shelf = month_of(args.shelf_life)
    except ValueError:
        print(f"blocked: --shelf-life {args.shelf_life!r} is not a number of months")
        return 2

    with open(args.results, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    if not rows:
        print(f"blocked: {args.results} has no data rows")
        return 2
    cols = {norm(h): h for h in headers}
    found = {}
    for canon, names in ALIASES.items():
        hit = next((cols[n] for n in names if n in cols), None)
        if hit:
            found[canon] = hit
    for item in args.map:
        if "=" not in item:
            print(f"blocked: --map {item!r} must be canonical=header")
            return 2
        k, v = item.split("=", 1)
        if v not in headers:
            print(f"blocked: --map {k}={v!r}: no such column; columns seen: {', '.join(headers)}")
            return 2
        found[k.strip()] = v
    missing = [c for c in REQUIRED if c not in found]
    if missing:
        print(f"columns seen: {', '.join(headers)}")
        print(f"blocked: cannot find column(s) {', '.join(missing)}; name them with --map {missing[0]}=<header>")
        return 2

    spec = {}
    if args.spec:
        if not args.spec.is_file():
            print(f"blocked: spec file {args.spec} not found")
            return 2
        try:
            spec = load_spec(args.spec)
        except (ValueError, OSError) as exc:
            print(f"blocked: cannot read spec file {args.spec}: {exc}")
            return 2
    has_row_limits = "lower" in found or "upper" in found
    if not spec and not has_row_limits:
        print("blocked: no specification limits; give --spec or lower/upper columns")
        return 2

    protocol, long_term = {}, list(args.long_term)
    if args.protocol:
        try:
            pdata = json.loads(args.protocol.read_text(encoding="utf-8"))
            for cond, info in pdata.get("conditions", {}).items():
                months = info.get("months", []) if isinstance(info, dict) else info
                protocol[cond] = sorted({Decimal(str(m)) for m in months})
                if isinstance(info, dict) and info.get("long_term") and not args.long_term:
                    long_term.append(cond)
        except (OSError, ValueError, InvalidOperation, AttributeError) as exc:
            print(f"blocked: cannot read protocol file {args.protocol}: {exc}")
            return 2

    fails, unver, warns = [], [], []
    data = {}  # (batch, cond, attr) -> list of (month, value or None, censored)
    tested = {}  # (batch, cond) -> {month: set(attr)}
    oos = 0
    readable = 0
    for i, row in enumerate(rows, start=2):
        batch = (row.get(found["batch"]) or "").strip() if "batch" in found else "-"
        cond = (row.get(found["condition"]) or "").strip()
        attr = (row.get(found["attribute"]) or "").strip()
        raw = (row.get(found["result"]) or "").strip()
        try:
            month = month_of(row.get(found["month"]))
        except ValueError:
            unver.append(f"row {i}: time point {row.get(found['month'])!r} is not a month")
            continue
        tested.setdefault((batch, cond), {}).setdefault(month, set()).add(attr)
        where = f"{attr} batch {batch} {cond} month {fmt(month)}"
        lower, upper = spec.get(attr, (None, None))
        try:
            if lower is None and "lower" in found:
                lower = num(row.get(found["lower"]))
            if upper is None and "upper" in found:
                upper = num(row.get(found["upper"]))
        except ValueError as exc:
            unver.append(f"row {i}: limit {exc} for {where} is not a number")
            continue
        censored = raw.startswith("<")
        try:
            value = num(raw.lstrip("<").strip())
        except ValueError:
            value = None
        if value is None:
            unver.append(f"row {i}: result {raw!r} for {where} is not a number")
            continue
        readable += 1
        series = data.setdefault((batch, cond, attr), [])
        series.append((month, None if censored else value, value))
        if lower is None and upper is None:
            unver.append(f"{where}: no specification limit for {attr}")
            continue
        if censored:
            if lower is not None:
                # "<x" says only that the value is below x, so it can never show the value is above a lower limit
                unver.append(f"{where}: result {raw} cannot be compared with lower limit {fmt(lower)}")
            elif upper is not None and value > upper:
                unver.append(f"{where}: result {raw} cannot be compared with upper limit {fmt(upper)}")
            continue
        if lower is not None and value < lower:
            fails.append(f"OOS {where}: {fmt(value)} is below the lower limit {fmt(lower)}")
            oos += 1
        elif upper is not None and value > upper:
            fails.append(f"OOS {where}: {fmt(value)} is above the upper limit {fmt(upper)}")
            oos += 1

    if readable == 0:
        for u in unver[:10]:
            print(f"NOT VERIFIED {u}")
        print("blocked: no readable results in the file")
        return 2
    print(f"checked {readable} results against limits: {oos} out of specification")

    conditions = sorted({c for (_, c) in tested})
    if not long_term:
        latest = {c: max(m for (b, cc), ms in tested.items() if cc == c for m in ms) for c in conditions}
        top = max(latest.values())
        long_term = [c for c in conditions if latest[c] == top]
        print(f"long-term condition(s) for the trend (latest time point, no --long-term or protocol flag): {', '.join(long_term)}")
    else:
        print(f"long-term condition(s) for the trend: {', '.join(long_term)}")
    for c in long_term:
        if c not in conditions:
            warns.append(f"long-term condition {c!r} has no results in the file")

    trended = 0
    for (batch, cond, attr), series in sorted(data.items()):
        if cond not in long_term:
            continue
        lower, upper = spec.get(attr, (None, None))
        if lower is None and upper is None and "lower" not in found and "upper" not in found:
            continue
        if lower is None and upper is None:
            # take limits from the first row that had them
            for r in rows:
                if (r.get(found["attribute"]) or "").strip() == attr:
                    try:
                        lower = num(r.get(found["lower"])) if "lower" in found else None
                        upper = num(r.get(found["upper"])) if "upper" in found else None
                    except ValueError:
                        pass
                    if lower is not None or upper is not None:
                        break
            if lower is None and upper is None:
                continue
        pts = [(float(m), float(v)) for m, v, _ in series if v is not None]
        months = {m for m, _ in pts}
        label = f"{attr} batch {batch} {cond}"
        if len(months) < min_points:
            unver.append(f"trend {label}: {len(months)} time point(s), {min_points} needed")
            continue
        slope, icept = fit(pts)
        trended += 1
        at_end = slope * float(shelf) + icept
        hit = crossing(slope, icept, lower, upper, float(shelf))
        last = max(months)
        line = (f"{label}: slope {slope:+.4f} per month, fitted {at_end:.3f} at month {fmt(shelf)}"
                f" (data to month {last:g})")
        if hit:
            t, name, lim = hit
            fails.append(f"TREND {label}: fitted line reaches the {name} limit {lim:g} at month {t:.1f},"
                         f" before the shelf life of {fmt(shelf)} months (slope {slope:+.4f} per month)")
        else:
            print(f"trend ok  {line}")
        if float(shelf) > last:
            warns.append(f"{label}: shelf life {fmt(shelf)} months is extrapolated beyond the data (month {last:g})")
    print(f"trended {trended} series to month {fmt(shelf)}")

    if protocol:
        checked_tp = 0
        for (batch, cond), by_month in sorted(tested.items()):
            plan = protocol.get(cond)
            if plan is None:
                warns.append(f"condition {cond!r} (batch {batch}) is not in the protocol")
                continue
            latest = max(by_month)
            attrs = set().union(*by_month.values())
            for m in plan:
                if m > latest:
                    continue
                checked_tp += 1
                have = by_month.get(m, set())
                if not have:
                    fails.append(f"MISSING batch {batch} {cond} month {fmt(m)}: no results at this protocol time point")
                elif attrs - have:
                    fails.append(f"MISSING batch {batch} {cond} month {fmt(m)}: no result for {', '.join(sorted(attrs - have))}")
            for m in sorted(by_month):
                if m not in plan:
                    warns.append(f"batch {batch} {cond} month {fmt(m)} is not a protocol time point")
        for cond in protocol:
            if not any(c == cond for (_, c) in tested):
                warns.append(f"protocol condition {cond!r} has no results in the file")
        print(f"checked {checked_tp} protocol time points up to the latest tested month per condition")
    else:
        unver.append("protocol time points: no --protocol file given, so missed pulls were not checked")

    print("note: the trend is the fitted line, not the ICH Q1E 95% confidence bound; poolability is not tested")
    for w in warns:
        print(f"WARN {w}")
    for u in unver:
        print(f"NOT VERIFIED {u}")
    for f in fails:
        print(f"FAIL {f}")
    if fails:
        kinds = []
        n_oos = sum(f.startswith("OOS") for f in fails)
        n_tr = sum(f.startswith("TREND") for f in fails)
        n_mis = sum(f.startswith("MISSING") for f in fails)
        if n_oos:
            kinds.append(f"{n_oos} out of specification")
        if n_tr:
            kinds.append(f"{n_tr} trend(s) crossing a limit before {fmt(shelf)} months")
        if n_mis:
            kinds.append(f"{n_mis} missing protocol time point(s)")
        print(f"RESULT fail: {'; '.join(kinds)}")
        return 1
    if unver:
        print(f"RESULT not verified: {len(unver)} item(s) could not be checked")
        return 2
    print(f"RESULT pass: {readable} results within limits, {trended} trend(s) stay inside to month {fmt(shelf)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
