#!/usr/bin/env python3
"""Work out unit economics from a table of periods, and show the inputs behind every figure. Read-only.

  unit_econ.py metrics.csv                         one row per period (month or quarter)
  unit_econ.py metrics.json --periods 6            only the last 6 periods
  unit_econ.py metrics.csv --map revenue=Sales --map sm_spend="Marketing spend"
  unit_econ.py metrics.csv --target ltv_cac=3 --target payback=12 --json NEW_FILE

Columns (names matched without case, spaces or underscores; rename with --map canonical=yours):
  period              label such as 2026-01 (month) or 2026-Q1 (quarter)
  revenue             revenue in the period
  cost_of_revenue     direct cost of delivering that revenue
  sm_spend            sales and marketing spend in the period
  new_customers       customers won in the period
  churned_customers   customers lost in the period
  active_customers    customers at the START of the period (use --active-at end if the column is end of period)

JSON input is a list of objects with the same keys, or {"periods": [...]}.

Figures, over the chosen periods (sums of the inputs, so one large month does not hide):
  CAC              = sm_spend / new_customers
  ARPA             = revenue / average active customers (average of start and end of each period)
  gross margin     = (revenue - cost_of_revenue) / revenue
  churn            = churned_customers / active customers at start
  LTV              = ARPA x gross margin / churn
  LTV:CAC          = LTV / CAC
  payback periods  = CAC / (ARPA x gross margin)
Each figure is printed with its formula and the exact numbers it used. A figure whose inputs make it
meaningless (zero churn, zero new customers, zero revenue) is withheld and named, never printed as a huge number.

--target ltv_cac=3 (at least), payback=12 (at most, in periods), gross_margin=60 (at least, percent),
churn=5 (at most, percent). Targets are the user's own; rules of thumb in references/benchmarks.json are
shown for information only and never fail the run.

This is arithmetic on the user's own numbers. It is not financial advice.

Exit codes: 0 = pass (every figure computed from enough periods, every target met)
            1 = fail (inputs contradict each other, a negative value, or a target missed)
            2 = not verified (a figure withheld, too few periods, mixed period lengths, unreadable values)
                or blocked (file missing or unreadable, a required column missing, a bad option)
"""
import argparse
import csv
import json
import os
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

REQUIRED = ["period", "revenue", "cost_of_revenue", "sm_spend", "new_customers", "churned_customers", "active_customers"]
NUMERIC = REQUIRED[1:]
TARGETS = {
    "ltv_cac": ("min", "LTV:CAC"),
    "payback": ("max", "payback periods"),
    "gross_margin": ("min", "gross margin %"),
    "churn": ("max", "churn % per period"),
}
HERE = pathlib.Path(__file__).resolve().parent.parent / "references"


def norm(name):
    return re.sub(r"[\s_\-]+", "", str(name).strip().lower())


def load_json_file(path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback


def parse_number(text):
    """Read 1,200 / $1,200.50 / (300) / -300 / 12.5 as Decimal. Return None when it is not a number."""
    if text is None:
        return None
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return Decimal(str(text))
    s = str(text).strip()
    if s == "":
        return None
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    s = re.sub(r"[\s,]", "", s)
    s = re.sub(r"^[^\d\-+.]+", "", s)  # leading currency symbol or code
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None
    return -value if negative else value


def period_kind(label):
    s = str(label).strip()
    if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", s) or re.fullmatch(r"(0?[1-9]|1[0-2])/\d{4}", s):
        return "month"
    if re.fullmatch(r"\d{4}-?Q[1-4]", s, re.I) or re.fullmatch(r"Q[1-4][\s-]?\d{4}", s, re.I):
        return "quarter"
    return "unknown"


def money(d):
    return f"{d.quantize(Decimal('0.01'), ROUND_HALF_UP):,}"


def ratio(d):
    return f"{d.quantize(Decimal('0.01'), ROUND_HALF_UP)}"


def pct(d):
    return f"{(d * 100).quantize(Decimal('0.01'), ROUND_HALF_UP)}%"


def fine(d):
    return f"{d.quantize(Decimal('0.0001'), ROUND_HALF_UP)}"


def plain(d):
    d = d.normalize()
    return f"{d:f}"


def blocked(msg, code=2):
    print(f"blocked: {msg}")
    return code


def read_rows(path):
    suffix = path.suffix.lower()
    text = path.read_text(encoding="utf-8-sig")
    if suffix == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("periods")
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise ValueError("JSON must be a list of objects or {\"periods\": [...]}")
        columns = []
        for r in data:
            for k in r:
                if k not in columns:
                    columns.append(k)
        return columns, data
    reader = csv.DictReader(text.splitlines())
    rows = [r for r in reader if any((v or "").strip() for v in r.values() if isinstance(v, str))]
    return list(reader.fieldnames or []), rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", help="CSV or JSON with one row per period")
    parser.add_argument("--map", action="append", default=[], metavar="CANONICAL=YOURS",
                        help="use your column name for a canonical one (repeatable)")
    parser.add_argument("--periods", type=int, default=0, help="use only the last N periods (default: all)")
    parser.add_argument("--min-periods", type=int, default=None, help="fewest periods for a verified result (default from references/defaults.json)")
    parser.add_argument("--active-at", choices=["start", "end"], default="start", help="whether active_customers is the start or end of each period")
    parser.add_argument("--target", action="append", default=[], metavar="NAME=VALUE",
                        help="your own target: ltv_cac (min), payback (max periods), gross_margin (min %%), churn (max %%)")
    parser.add_argument("--json", metavar="NEW_FILE", help="also write the result to this new file (refuses to overwrite)")
    args = parser.parse_args()

    defaults = load_json_file(HERE / "defaults.json", {})
    min_periods = args.min_periods or int(defaults.get("min_periods", {}).get("value", 3))
    benchmarks = load_json_file(HERE / "benchmarks.json", {})

    targets = {}
    for t in args.target:
        if "=" not in t:
            return blocked(f"--target '{t}' is not NAME=VALUE")
        name, value = t.split("=", 1)
        name = name.strip().lower()
        if name not in TARGETS:
            return blocked(f"--target '{name}' is unknown; use one of {', '.join(TARGETS)}")
        number = parse_number(value.rstrip("%"))
        if number is None:
            return blocked(f"--target {name} value '{value}' is not a number")
        targets[name] = number

    if args.json and os.path.exists(args.json):
        return blocked(f"--json file {args.json} already exists; give a new file name")

    path = pathlib.Path(args.file)
    if not path.is_file():
        return blocked(f"file not found: {path}")
    try:
        columns, rows = read_rows(path)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return blocked(f"cannot read {path}: {exc}")
    if not rows:
        return blocked(f"{path} has no data rows")

    mapping = {}
    for m in args.map:
        if "=" not in m:
            return blocked(f"--map '{m}' is not CANONICAL=YOURS")
        canon, yours = (x.strip() for x in m.split("=", 1))
        if canon not in REQUIRED:
            return blocked(f"--map '{canon}' is not a known column; known: {', '.join(REQUIRED)}")
        mapping[canon] = yours
    by_norm = {norm(c): c for c in columns}
    source = {}
    missing = []
    for canon in REQUIRED:
        wanted = mapping.get(canon, canon)
        col = wanted if wanted in columns else by_norm.get(norm(wanted))
        if col is None:
            missing.append(canon)
        else:
            source[canon] = col
    if missing:
        print(f"columns found: {', '.join(columns)}")
        return blocked(f"required column(s) missing: {', '.join(missing)}; rename with --map {missing[0]}=<your column>")

    fails, unverified, notes = [], [], []
    periods = []
    for i, r in enumerate(rows, 1):
        label = str(r.get(source["period"], "")).strip() or f"row {i}"
        values, bad = {}, []
        for key in NUMERIC:
            v = parse_number(r.get(source[key]))
            if v is None:
                bad.append(f"{key}='{r.get(source[key])}'")
            values[key] = v
        if bad:
            unverified.append(f"period {label}: not a number: {', '.join(bad)}; period left out")
            continue
        periods.append((label, values))

    if args.periods and args.periods > 0 and len(periods) > args.periods:
        notes.append(f"using the last {args.periods} of {len(periods)} periods (--periods)")
        periods = periods[-args.periods:]
    if not periods:
        print("\n".join(f"  [not verified] {u}" for u in unverified))
        return blocked("no period has readable numbers")

    kinds = {period_kind(label) for label, _ in periods}
    known = kinds - {"unknown"}
    if len(known) > 1:
        unverified.append(f"periods mix lengths ({', '.join(sorted(known))}); figures per period mean nothing until they are one length")
        unit = "period"
    elif known:
        unit = known.pop()
        if "unknown" in kinds:
            unverified.append("some period labels are not a month or quarter; period length not confirmed")
    else:
        unit = "period"
        notes.append("period labels are not YYYY-MM or YYYY-Qn; figures are per period as given")
    if len(periods) < min_periods:
        unverified.append(f"only {len(periods)} period(s); at least {min_periods} needed for a verified result")

    # Per-period table and contradictions.
    print(f"Unit economics from {path.name}: {len(periods)} {unit}(s), {periods[0][0]} to {periods[-1][0]}")
    print(f"active_customers read as {args.active_at} of each period")
    print("\nPER PERIOD")
    print("  period | revenue | cost_of_revenue | sm_spend | new | churned | active start | active end")
    tot = {k: Decimal(0) for k in NUMERIC}
    start_sum = avg_sum = Decimal(0)
    for label, v in periods:
        for key in NUMERIC:
            if v[key] < 0:
                fails.append(f"period {label}: {key} is negative ({plain(v[key])})")
        if args.active_at == "start":
            start = v["active_customers"]
            end = start + v["new_customers"] - v["churned_customers"]
        else:
            end = v["active_customers"]
            start = end - v["new_customers"] + v["churned_customers"]
        if v["churned_customers"] > start:
            fails.append(f"period {label}: churned_customers {plain(v['churned_customers'])} is more than the {plain(start)} active at start")
        if start < 0 or end < 0:
            fails.append(f"period {label}: active customers come out negative (start {plain(start)}, end {plain(end)})")
        for key in NUMERIC:
            tot[key] += v[key]
        start_sum += start
        avg_sum += (start + end) / 2
        print(f"  {label} | {plain(v['revenue'])} | {plain(v['cost_of_revenue'])} | {plain(v['sm_spend'])} | "
              f"{plain(v['new_customers'])} | {plain(v['churned_customers'])} | {plain(start)} | {plain(end)}")

    figures, withheld = {}, []
    print(f"\nFIGURES over {len(periods)} {unit}(s) (sums of the periods above)")

    def show(name, formula, value, fmt):
        figures[name] = value
        print(f"  {name:<16} = {formula} = {fmt(value)}")

    if tot["new_customers"] > 0:
        show("CAC", f"sm_spend / new_customers = {plain(tot['sm_spend'])} / {plain(tot['new_customers'])}",
             tot["sm_spend"] / tot["new_customers"], money)
    else:
        withheld.append("CAC withheld: no new customers in these periods, so cost per new customer has no meaning")
    if avg_sum > 0:
        show("ARPA", f"revenue / customer-{unit}s = {plain(tot['revenue'])} / {plain(avg_sum)}",
             tot["revenue"] / avg_sum, money)
    else:
        withheld.append("ARPA withheld: no active customers")
    if tot["revenue"] > 0:
        show("gross margin", f"(revenue - cost_of_revenue) / revenue = ({plain(tot['revenue'])} - {plain(tot['cost_of_revenue'])}) / {plain(tot['revenue'])}",
             (tot["revenue"] - tot["cost_of_revenue"]) / tot["revenue"], pct)
    else:
        withheld.append("gross margin withheld: revenue is zero")
    if start_sum > 0:
        show("churn", f"churned / active at start = {plain(tot['churned_customers'])} / {plain(start_sum)}",
             tot["churned_customers"] / start_sum, pct)
    else:
        withheld.append("churn withheld: no customers at the start of any period")

    arpa, gm, churn, cac = figures.get("ARPA"), figures.get("gross margin"), figures.get("churn"), figures.get("CAC")
    if arpa is not None and gm is not None and churn is not None:
        if churn > 0:
            show("LTV", f"ARPA x gross margin / churn = {fine(arpa)} x {fine(gm)} / {fine(churn)}", arpa * gm / churn, money)
        else:
            withheld.append("LTV withheld: churn is zero in these periods, so lifetime value cannot be estimated (it is not infinite; there is not enough history)")
    else:
        withheld.append("LTV withheld: ARPA, gross margin or churn is missing")
    ltv = figures.get("LTV")
    if ltv is not None and cac is not None and cac > 0:
        show("LTV:CAC", f"LTV / CAC = {fine(ltv)} / {fine(cac)}", ltv / cac, ratio)
    else:
        withheld.append("LTV:CAC withheld: LTV or CAC is missing")
    if cac is not None and arpa is not None and gm is not None and arpa * gm > 0:
        show("payback", f"CAC / (ARPA x gross margin) = {fine(cac)} / ({fine(arpa)} x {fine(gm)}) ({unit}s)", cac / (arpa * gm), ratio)
    else:
        withheld.append("payback withheld: CAC missing, or ARPA x gross margin is zero or negative")
    unverified.extend(withheld)

    # Targets: the user's own.
    key_of = {"ltv_cac": "LTV:CAC", "payback": "payback", "gross_margin": "gross margin", "churn": "churn"}
    if targets:
        print("\nTARGETS (yours)")
    for name, want in targets.items():
        kind, label = TARGETS[name]
        value = figures.get(key_of[name])
        if value is None:
            unverified.append(f"target {name} not checked: the figure was withheld")
            print(f"  [not verified] {label}: figure withheld")
            continue
        shown = value * 100 if name in ("gross_margin", "churn") else value
        ok = shown >= want if kind == "min" else shown <= want
        word = "at least" if kind == "min" else "at most"
        line = f"{label} {ratio(shown)} against your target {word} {plain(want)}"
        print(f"  [{'ok' if ok else 'fail'}] {line}")
        if not ok:
            fails.append(f"target missed: {line}")

    # Rules of thumb: information only.
    rules = [(k, v) for k, v in benchmarks.items() if isinstance(v, dict) and "value" in v]
    if rules:
        print("\nRULES OF THUMB (information only, never a fail)")
        for k, v in rules:
            value = figures.get(key_of.get(k, ""))
            mark = "" if v.get("verified") else " [unverified]"
            got = "withheld" if value is None else ratio(value)
            print(f"  {k}: yours {got}; often quoted {v.get('direction', '')} {v['value']} ({v.get('source', '')}, checked {v.get('checked', '?')}){mark}")

    for n in notes:
        print(f"note: {n}")
    if unverified:
        print("\nNOT VERIFIED")
        for u in unverified:
            print(f"  - {u}")
    if fails:
        print("\nFAILED")
        for f in fails:
            print(f"  - {f}")
    print("\nArithmetic on your own numbers, not financial advice. A qualified person signs off before these figures are relied on.")

    if args.json:
        out = {"file": str(path), "periods": [p[0] for p in periods], "unit": unit,
               "figures": {k: str(v) for k, v in figures.items()}, "withheld": withheld,
               "fails": fails, "not_verified": unverified, "targets": {k: str(v) for k, v in targets.items()}}
        try:
            with open(args.json, "x", encoding="utf-8") as fh:
                json.dump(out, fh, indent=2)
            print(f"wrote {args.json}")
        except FileExistsError:
            return blocked(f"--json file {args.json} already exists")

    if fails:
        print(f"RESULT fail: {fails[0]}" + (f" (and {len(fails) - 1} more)" if len(fails) > 1 else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {unverified[0]}" + (f" (and {len(unverified) - 1} more)" if len(unverified) > 1 else ""))
        return 2
    print(f"RESULT pass: every figure computed from {len(periods)} {unit}(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
