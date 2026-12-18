#!/usr/bin/env python3
"""Check process data against control limits and the Western Electric run rules. Read-only.

  spc_check.py data.csv                                   individuals chart, limits computed from the data
  spc_check.py data.csv --value weight_g --id sample      name the value column and a label column
  spc_check.py data.csv --subgroup lot                    X-bar and R chart, rows grouped by the lot column
  spc_check.py data.csv --center 500 --ucl 506 --lcl 494  use given limits instead of computing them
  spc_check.py data.csv --center 10 --sigma 0.1           given centre line and sigma
  spc_check.py data.csv --baseline 25                     compute limits from the first 25 points only
  spc_check.py data.csv --rules 1,4 --out report.json     only rules 1 and 4; write a NEW JSON report

Charts:
  individuals  one value per row. Limits: mean +/- 3 sigma, sigma = average moving range / d2 (n = 2).
               The moving-range chart is checked against rule 1 (MR above D4 x average MR).
  x-bar / R    --subgroup groups rows with the same subgroup value, in order of first appearance (2 to 10 per subgroup,
               all the same size). Limits: grand mean +/- A2 x average range. The R chart is checked
               against rule 1 (range above D4 x R-bar or below D3 x R-bar).
  given        --center with --ucl and --lcl (zones from each side's width / 3), or --center with --sigma.

Run rules (references/spc-rules.json; Western Electric zone rules), on the main chart:
  1  one point beyond 3 sigma (outside a control limit)
  2  2 of 3 points in a row beyond 2 sigma on the same side
  3  4 of 5 points in a row beyond 1 sigma on the same side
  4  8 points in a row on the same side of the centre line
Overlapping windows of the same rule and side are merged into one finding that lists the points involved.
"Beyond" is strictly beyond; a point exactly on the centre line breaks a run.

Points are numbered from 1 in file order (subgroups from 1 in order of appearance); --id adds a label.
Empty or unreadable values are listed and left out of the chart; that makes the result not verified
unless a rule already failed. Computed limits from fewer than 20 points are flagged as not verified.

Exit codes: 0 = pass (no rule broken), 1 = fail (a rule broken; each one listed with its points),
            2 = not verified (unreadable values, too few points for computed limits, zero-width limits)
                or blocked (no file, no value column, bad limits, unequal subgroups). Last line is the result.
"""
import argparse
import csv
import json
import math
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "spc-rules.json"
VALUE_NAMES = ["value", "measurement", "reading", "result", "x", "measure", "observation"]


def done(code, line):
    print(line)
    return code


def fmt(x):
    return f"{x:.6g}"


def to_num(text):
    s = (text or "").strip().replace(",", "")
    if s == "":
        return None
    v = float(s)
    if math.isnan(v) or math.isinf(v):
        raise ValueError(s)
    return v


def pick_column(header, rows, wanted, label):
    if wanted:
        if wanted in header:
            return wanted
        return None
    low = {h.strip().lower(): h for h in header}
    for name in VALUE_NAMES:
        if name in low:
            return low[name]
    numeric = []
    for h in header:
        ok = 0
        for r in rows[:50]:
            try:
                if to_num(r.get(h)) is not None:
                    ok += 1
            except ValueError:
                ok = -1
                break
        if ok > 0:
            numeric.append(h)
    return numeric[0] if len(numeric) == 1 else None


def find_runs(points, rule, cl, su, sl, window, count, k):
    """Return merged findings: list of (side, [point indexes])."""
    def side(v, s):
        # a value on a zone boundary (to float rounding, e.g. 25.42 on a 2-sigma line from given limits) is not beyond
        b = cl + k * su if s == "upper" else cl - k * sl
        tol = 1e-9 * max(1.0, abs(b))
        return v > b + tol if s == "upper" else v < b - tol
    findings = []
    for s in ("upper", "lower"):
        current = None  # (start, end, set of flagged)
        for end in range(window - 1, len(points)):
            win = range(end - window + 1, end + 1)
            hits = [i for i in win if side(points[i][1], s)]
            if len(hits) >= count:
                if current and win[0] <= current[1]:
                    current = (current[0], end, current[2] | set(hits))
                else:
                    if current:
                        findings.append((s, sorted(current[2])))
                    current = (win[0], end, set(hits))
        if current:
            findings.append((s, sorted(current[2])))
    findings.sort(key=lambda f: f[1][0])
    return findings


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("data", type=pathlib.Path, help="CSV file of measurements in time order")
    ap.add_argument("--value", help="column with the measured value (found by name if left out)")
    ap.add_argument("--id", help="column used as a label for each point (sample number, time)")
    ap.add_argument("--subgroup", help="column that groups rows into subgroups (X-bar and R chart)")
    ap.add_argument("--center", type=float, help="given centre line")
    ap.add_argument("--ucl", type=float, help="given upper control limit")
    ap.add_argument("--lcl", type=float, help="given lower control limit")
    ap.add_argument("--sigma", type=float, help="given sigma of the plotted statistic (with --center)")
    ap.add_argument("--baseline", type=int, help="compute limits from the first N points or subgroups only")
    ap.add_argument("--rules", default="1,2,3,4", help="rules to apply, comma separated (default 1,2,3,4)")
    ap.add_argument("--out", type=pathlib.Path, help="write a JSON report to this NEW file (refuses to overwrite)")
    args = ap.parse_args()

    try:
        ref = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return done(2, f"blocked: cannot read {RULES_FILE.name}: {exc}")
    if args.out and args.out.exists():
        return done(2, f"blocked: {args.out} exists; give a new file name for --out")
    try:
        chosen = sorted({r.strip() for r in args.rules.split(",") if r.strip()})
    except AttributeError:
        chosen = []
    bad_rules = [r for r in chosen if r not in ref["rules"]]
    if not chosen or bad_rules:
        return done(2, f"blocked: unknown rule(s) {', '.join(bad_rules) or '(none given)'}; use 1 to 4")

    if not args.data.is_file():
        return done(2, f"blocked: {args.data} not found")
    try:
        with open(args.data, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            header = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return done(2, f"blocked: cannot read {args.data}: {exc}")
    print(f"file: {args.data} ({len(rows)} rows; columns: {', '.join(header)})")
    if not rows:
        return done(2, "blocked: the file has no data rows")
    col = pick_column(header, rows, args.value, "value")
    if not col:
        return done(2, f"blocked: no value column found; name it with --value (columns: {', '.join(header)})")
    for opt in ("id", "subgroup"):
        name = getattr(args, opt)
        if name and name not in header:
            return done(2, f"blocked: --{opt} column '{name}' not in the file (columns: {', '.join(header)})")
    print(f"value column: {col}")

    not_verified, unverified_refs = [], []
    raw = []  # (row number, label, value, group)
    for n, r in enumerate(rows, start=2):
        label = (r.get(args.id) or "").strip() if args.id else ""
        try:
            v = to_num(r.get(col))
        except ValueError:
            not_verified.append(f"row {n}{' (' + label + ')' if label else ''}: value {r.get(col)!r} is not a number; left out")
            continue
        if v is None:
            not_verified.append(f"row {n}{' (' + label + ')' if label else ''}: value is empty; left out")
            continue
        raw.append((n, label, v, (r.get(args.subgroup) or "").strip() if args.subgroup else None))

    consts = ref["constants"]["value"]
    # build plotted points: (label, value) and the range series
    if args.subgroup:
        groups, order = {}, []
        for n, label, v, g in raw:
            if g not in groups:
                groups[g] = []
                order.append(g)
            groups[g].append(v)
        sizes = sorted({len(groups[g]) for g in order})
        if len(sizes) != 1:
            return done(2, f"blocked: subgroup sizes differ ({', '.join(map(str, sizes))}); X-bar and R limits need one size")
        size = sizes[0]
        if str(size) not in consts:
            return done(2, f"blocked: subgroup size {size}; this script handles 2 to 10 per subgroup")
        points = [(f"subgroup {g}", sum(groups[g]) / size) for g in order]
        ranges = [(f"subgroup {g}", max(groups[g]) - min(groups[g])) for g in order]
        chart = f"X-bar and R, subgroup size {size}"
    else:
        size = 1
        points = [(lab or f"row {n}", v) for n, lab, v, _ in raw]
        ranges = [(points[i][0], abs(points[i][1] - points[i - 1][1])) for i in range(1, len(points))]
        chart = "individuals and moving range"
    print(f"chart: {chart}; {len(points)} points")
    if len(points) < 2:
        return done(2, "blocked: fewer than 2 usable points")

    # limits
    given = args.center is not None
    for opt in ("center", "ucl", "lcl", "sigma"):
        v = getattr(args, opt)
        if v is not None and not math.isfinite(v):
            return done(2, f"blocked: --{opt} must be a finite number")
    if (args.ucl is not None or args.lcl is not None or args.sigma is not None) and not given:
        return done(2, "blocked: --ucl, --lcl and --sigma need --center")
    rbar = None
    if given:
        cl = args.center
        if args.sigma is not None:
            if args.ucl is not None or args.lcl is not None:
                return done(2, "blocked: give either --sigma or --ucl/--lcl, not both")
            if args.sigma <= 0:
                return done(2, "blocked: --sigma must be above 0")
            su = sl = args.sigma
        elif args.ucl is not None and args.lcl is not None:
            if not args.lcl < cl < args.ucl:
                return done(2, f"blocked: limits must satisfy LCL < centre < UCL (got {fmt(args.lcl)} < {fmt(cl)} < {fmt(args.ucl)})")
            su, sl = (args.ucl - cl) / 3, (cl - args.lcl) / 3
            if abs(su - sl) > 1e-9 * max(abs(su), abs(sl)):
                print("note: the given limits are not symmetric; each side's zones use its own width / 3")
        else:
            return done(2, "blocked: with --center give both --ucl and --lcl, or --sigma")
        print(f"limits: given; centre {fmt(cl)}, UCL {fmt(cl + 3 * su)}, LCL {fmt(cl - 3 * sl)}")
        base = None
    else:
        base = args.baseline or len(points)
        if base < 2 or base > len(points):
            return done(2, f"blocked: --baseline {args.baseline} is outside 2..{len(points)}")
        bp = points[:base]
        cl = sum(v for _, v in bp) / base
        if args.subgroup:
            br = ranges[:base]
        else:
            br = ranges[:base - 1]
        rbar = sum(r for _, r in br) / len(br)
        c = consts[str(size if size > 1 else 2)]
        if args.subgroup:
            sigma = c["A2"] * rbar / 3
        else:
            sigma = rbar / c["d2"]
        su = sl = sigma
        unverified_refs.append("control chart constants (references/spc-rules.json, verified false)")
        print(f"limits: computed from points 1-{base}; centre {fmt(cl)}, sigma {fmt(sigma)}, "
              f"UCL {fmt(cl + 3 * sigma)}, LCL {fmt(cl - 3 * sigma)}")
        minimum = ref["min_points_for_limits"]["value"]
        if base < minimum:
            not_verified.append(f"limits computed from {base} points; at least {minimum} are needed for stable limits "
                                "(give known limits with --center/--ucl/--lcl, or more data)")
        if sigma == 0:
            return done(2, "RESULT not verified: all values in the baseline are the same, so the limits have zero width")

    rules_text = ref["rules"]
    unverified_refs.append("run rule definitions (references/spc-rules.json, verified false)")
    findings = []
    for r in chosen:
        spec = rules_text[r]["value"]
        for s, idx in find_runs(points, r, cl, su, sl, spec["window"], spec["count"], spec["beyond_sigma"]):
            findings.append((int(r), s, idx))
    findings.sort(key=lambda f: (f[2][0], f[0]))

    # range chart, rule 1 only
    range_hits = []
    if rbar is not None and "1" in chosen:
        c = consts[str(size if size > 1 else 2)]
        rucl, rlcl = c["D4"] * rbar, c["D3"] * rbar
        name = "R" if args.subgroup else "moving range"
        print(f"{name} chart: R-bar {fmt(rbar)}, UCL {fmt(rucl)}" + (f", LCL {fmt(rlcl)}" if rlcl > 0 else ""))
        offset = 1 if args.subgroup else 2
        for i, (lab, rv) in enumerate(ranges):
            if rv > rucl or (rlcl > 0 and rv < rlcl):
                range_hits.append((i + offset, lab, rv, "above" if rv > rucl else "below"))
    elif given:
        print("range chart: not checked (limits were given for the main chart only)")

    def point_name(i):
        lab = points[i][0]
        return f"{i + 1}" + (f" ({lab})" if args.id or args.subgroup else "")

    print(f"rules applied: {', '.join(chosen)}")
    for r in chosen:
        print(f"  rule {r}: {rules_text[r]['text']}")
    for rule, s, idx in findings:
        vals = ", ".join(fmt(points[i][1]) for i in idx)
        print(f"FAIL rule {rule} ({s} side): points {', '.join(point_name(i) for i in idx)}; values {vals}")
    for pos, lab, rv, where in range_hits:
        name = "R chart" if args.subgroup else "moving range chart"
        print(f"FAIL rule 1 on the {name} ({where} limit): point {pos}" + (f" ({lab})" if args.id or args.subgroup else "")
              + f"; range {fmt(rv)}")
    for item in not_verified:
        print(f"NOT VERIFIED {item}")
    for item in unverified_refs:
        print(f"note: {item}")

    if args.out:
        report = {"file": str(args.data), "chart": chart, "centre": cl, "ucl": cl + 3 * su, "lcl": cl - 3 * sl,
                  "limits": "given" if given else f"computed from points 1-{base}",
                  "rules": chosen,
                  "violations": [{"rule": r, "side": s, "points": [i + 1 for i in idx],
                                  "labels": [points[i][0] for i in idx]} for r, s, idx in findings],
                  "range_chart_violations": [{"point": p, "label": lab, "range": rv, "side": w}
                                             for p, lab, rv, w in range_hits],
                  "not_verified": not_verified}
        try:
            with open(args.out, "x", encoding="utf-8") as fh:
                json.dump(report, fh, indent=2)
        except OSError as exc:
            return done(2, f"blocked: cannot write {args.out}: {exc}")
        print(f"report written: {args.out}")

    total = len(findings) + len(range_hits)
    if total:
        rules_hit = sorted({f[0] for f in findings} | ({1} if range_hits else set()))
        return done(1, f"RESULT fail: {total} rule violation(s) (rules {', '.join(map(str, rules_hit))}) in {len(points)} points")
    if not_verified:
        return done(2, f"RESULT not verified: {len(not_verified)} item(s): " + "; ".join(not_verified)[:300])
    return done(0, f"RESULT pass: no rule broken in {len(points)} points (rules {', '.join(chosen)})")


if __name__ == "__main__":
    sys.exit(main())
