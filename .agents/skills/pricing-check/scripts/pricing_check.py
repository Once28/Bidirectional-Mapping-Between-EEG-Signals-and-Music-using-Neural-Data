#!/usr/bin/env python3
"""Checks that a price list's plans and tiers are consistent with each other. Read-only.

  pricing_check.py plans.csv                               tiers in file order, cheapest first
  pricing_check.py plans.json --limit-col seats --per seats
  pricing_check.py plans.csv --margin-floor 70             fail a plan whose gross margin is under 70%
  pricing_check.py plans.csv --currency USD --allow-dropped

Input: a CSV or JSON file (a list of objects, or {"plans": [...]}) with one row per plan. Columns are found by
name: name/plan, rank/tier/order (optional), currency, monthly price, annual price (optional), stated annual
discount % (optional), features (a ";" list, optional) and unit cost per plan (optional). Limit columns are
every column named with --limit-col, plus every column whose name starts with "limit_". An empty cell or
"unlimited" in a limit column means no limit. Override a name with --map field=Column (fields: name, rank,
currency, monthly, annual, discount, features, cost).

Plans are ordered by rank when a rank column exists, otherwise by file order (first = lowest tier).

Checks:
  - price ladder: no plan's monthly price is below a lower tier's (fail)
  - limits: no limit shrinks going up a tier (fail)
  - features: a higher tier keeps every feature of every lower tier, unless --allow-dropped (fail)
  - annual price: below 12 x monthly; a stated discount % matches the real one within --tolerance points (fail)
  - per-unit ladder (--per LIMIT): monthly price per unit of that limit, listed; with --per-unit-must-fall a
    bigger plan that costs more per unit fails
  - gross margin when a unit cost is given: listed; under --margin-floor (no default) fails. The rule of thumb in
    references/benchmarks.json is printed for information only and never fails the run
  - currencies: plans in more than one currency block the run unless --currency names the one to check

End states (the last line printed):
  RESULT pass               every check that applies ran and held
  RESULT fail: ...          a check ran and failed; each failure names the plans and the numbers
  RESULT not verified: ...  a plan's price or a limit could not be read; those plans are named and the checks
                            that need them are skipped
  blocked: ...              no file, no name or monthly price column, mixed currencies without --currency
Exit codes: 0 pass, 1 fail, 2 not verified or blocked.

This is arithmetic on the user's own price list. It is not pricing or financial advice.
"""
import argparse
import csv
import decimal
import json
import pathlib
import re
import sys

D = decimal.Decimal
BENCHMARKS = pathlib.Path(__file__).resolve().parent.parent / "references" / "benchmarks.json"

NAMES = {
    "name": ["name", "plan", "plan name", "tier name", "product"],
    "rank": ["rank", "tier", "order", "level", "position"],
    "currency": ["currency", "cur", "ccy"],
    "monthly": ["monthly", "monthly price", "price", "price per month", "monthly_price", "price_monthly", "per month"],
    "annual": ["annual", "annual price", "yearly", "yearly price", "annual_price", "price_annual", "price per year"],
    "discount": ["discount", "annual discount", "annual discount %", "discount %", "discount_pct",
                 "annual_discount", "annual_discount_pct", "stated discount"],
    "features": ["features", "feature list", "includes"],
    "cost": ["cost", "unit cost", "unit_cost", "cost per plan", "cost per month", "cogs", "cost_monthly"],
}
UNLIMITED = {"", "unlimited", "inf", "infinite", "no limit", "∞", "-"}


def blocked(text):
    print(f"blocked: {text}")
    return 2


def norm(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower().replace("_", " "))


def parse_number(text):
    """Decimal from a price or limit cell; raises ValueError when it cannot be read."""
    raw = str(text).strip()
    raw = re.sub(r"^[^\d\-.(]+", "", raw)          # leading currency symbol or code
    raw = re.sub(r"[^\d.\-]+$", "", raw)           # trailing % or unit word
    raw = raw.replace(",", "")
    if raw.startswith("(") and raw.endswith(")"):
        raw = "-" + raw[1:-1]
    if not raw:
        raise ValueError(text)
    try:
        return D(raw)
    except decimal.InvalidOperation:
        raise ValueError(text)


def money(value):
    return f"{value:,.2f}"


def pct(value):
    return f"{value.quantize(D('0.01'))}%"


def load_rows(path):
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("plans") or data.get("tiers") or []
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise ValueError("JSON must be a list of plan objects or {\"plans\": [...]}")
        rows = []
        for r in data:
            row = {}
            for k, v in r.items():
                if isinstance(v, list):
                    v = ";".join(str(x) for x in v)
                row[str(k)] = "" if v is None else str(v)
            rows.append(row)
        return rows
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def find_columns(headers, mapping):
    found = {}
    lower = {norm(h): h for h in headers}
    for field, names in NAMES.items():
        if field in mapping:
            if mapping[field] not in headers:
                return None, f"--map {field}={mapping[field]}: no such column (columns: {', '.join(headers)})"
            found[field] = mapping[field]
            continue
        taken = set(mapping.values())
        for n in names:
            if norm(n) in lower and lower[norm(n)] not in taken:
                found[field] = lower[norm(n)]
                break
    return found, None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plans", help="CSV or JSON file with one row per plan")
    parser.add_argument("--map", action="append", default=[], metavar="FIELD=COLUMN",
                        help="column for a field: name, rank, currency, monthly, annual, discount, features, cost")
    parser.add_argument("--limit-col", action="append", default=[], metavar="COLUMN",
                        help="a numeric limit column (repeatable); columns starting with limit_ are added")
    parser.add_argument("--per", metavar="LIMIT", help="list monthly price per unit of this limit column")
    parser.add_argument("--per-unit-must-fall", action="store_true",
                        help="fail when a bigger plan costs more per unit of --per than a smaller one")
    parser.add_argument("--allow-dropped", action="store_true", help="a higher tier may drop a lower tier's feature")
    parser.add_argument("--margin-floor", type=D, metavar="PCT", help="fail a plan whose gross margin is below this")
    parser.add_argument("--currency", help="check only plans in this currency when the file mixes currencies")
    parser.add_argument("--tolerance", type=D, default=D("1"),
                        help="allowed gap in percentage points between a stated and the real annual discount (default 1)")
    args = parser.parse_args()

    path = pathlib.Path(args.plans)
    if not path.is_file():
        return blocked(f"no file at {path}")
    if path.suffix.lower() in (".xlsx", ".xls", ".numbers"):
        return blocked(f"{path.name} is a spreadsheet; export the plans sheet to CSV (or run sheet-audit first)")
    mapping = {}
    for item in args.map:
        if "=" not in item:
            return blocked(f"--map needs FIELD=COLUMN, got '{item}'")
        k, v = item.split("=", 1)
        if k.strip() not in NAMES:
            return blocked(f"--map field '{k}' is not one of {', '.join(NAMES)}")
        mapping[k.strip()] = v.strip()
    try:
        rows = load_rows(path)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return blocked(f"could not read {path.name}: {exc}")
    if not rows:
        return blocked(f"{path.name} has no plan rows")
    headers = list(rows[0].keys())
    cols, err = find_columns(headers, mapping)
    if err:
        return blocked(err)
    missing = [f for f in ("name", "monthly") if f not in cols]
    if missing:
        return blocked(f"no {' or '.join(missing)} column found (columns: {', '.join(headers)}); use --map")

    limit_cols = []
    for c in args.limit_col:
        if c not in headers:
            return blocked(f"--limit-col {c}: no such column (columns: {', '.join(headers)})")
        limit_cols.append(c)
    limit_cols += [h for h in headers if norm(h).startswith("limit ") and h not in limit_cols]
    if args.per and args.per not in limit_cols:
        if args.per in headers:
            limit_cols.append(args.per)
        else:
            return blocked(f"--per {args.per}: no such column (columns: {', '.join(headers)})")

    print(f"pricing check: {path.name}, {len(rows)} plans")
    unreadable, failures, notes = [], [], []

    # currency
    currencies = sorted({(r.get(cols["currency"]) or "").strip().upper() for r in rows}) if "currency" in cols else []
    currencies = [c for c in currencies if c]
    if len(currencies) > 1 and not args.currency:
        return blocked(f"plans are in more than one currency ({', '.join(currencies)}); rerun with --currency")
    if args.currency and "currency" in cols:
        kept = [r for r in rows if (r.get(cols["currency"]) or "").strip().upper() == args.currency.upper()]
        left = len(rows) - len(kept)
        if not kept:
            return blocked(f"no plan is in {args.currency}")
        if left:
            notes.append(f"{left} plan(s) in other currencies left out")
        rows = kept
    cur = args.currency.upper() if args.currency else (currencies[0] if currencies else "")

    # order
    if "rank" in cols and "rank" not in mapping:
        try:
            [parse_number(r[cols["rank"]]) for r in rows]
        except ValueError:
            print(f"note: column '{cols['rank']}' is not numeric, so it is not used as the tier order")
            del cols["rank"]
    if "rank" in cols:
        try:
            rows = sorted(rows, key=lambda r: parse_number(r[cols["rank"]]))
            print(f"order: by column '{cols['rank']}'")
        except ValueError:
            return blocked(f"rank column '{cols['rank']}' has a value that is not a number")
    else:
        print("order: file order, first row = lowest tier")

    plans = []
    for r in rows:
        p = {"name": (r.get(cols["name"]) or "").strip() or "(no name)", "ok": True}
        try:
            p["monthly"] = parse_number(r.get(cols["monthly"], ""))
            if p["monthly"] < 0:
                raise ValueError("negative")
        except ValueError:
            p["monthly"], p["ok"] = None, False
            unreadable.append(f"{p['name']}: monthly price '{r.get(cols['monthly'], '')}'")
        for field in ("annual", "discount", "cost"):
            p[field] = None
            if field in cols and (r.get(cols[field]) or "").strip():
                try:
                    p[field] = parse_number(r[cols[field]])
                except ValueError:
                    unreadable.append(f"{p['name']}: {field} '{r[cols[field]]}'")
        p["limits"] = {}
        for c in limit_cols:
            raw = (r.get(c) or "").strip()
            if raw.lower() in UNLIMITED:
                p["limits"][c] = None              # unlimited
                continue
            try:
                p["limits"][c] = parse_number(raw)
            except ValueError:
                p["limits"][c] = "bad"
                unreadable.append(f"{p['name']}: limit {c} '{raw}'")
        feats = (r.get(cols["features"]) or "") if "features" in cols else ""
        p["features"] = [f.strip() for f in re.split(r"[;|]", feats) if f.strip()]
        plans.append(p)

    print("\nplans (lowest tier first):")
    for p in plans:
        price = money(p["monthly"]) if p["monthly"] is not None else "?"
        lim = ", ".join(f"{k}={'unlimited' if v is None else v}" for k, v in p["limits"].items())
        print(f"  {p['name']}: {price} {cur}/month" + (f"; {lim}" if lim else ""))

    # 1 price ladder
    print("\nprice ladder:")
    highest = None
    for p in plans:
        if p["monthly"] is None:
            continue
        if highest and p["monthly"] < highest["monthly"]:
            failures.append(f"price ladder: {p['name']} ({money(p['monthly'])}) costs less than lower tier "
                            f"{highest['name']} ({money(highest['monthly'])})")
        if not highest or p["monthly"] >= highest["monthly"]:
            highest = p
    print("  ok" if not any(f.startswith("price ladder") for f in failures) else "  FAIL (see below)")

    # 2 limits
    if limit_cols:
        print("\nlimits:")
        for c in limit_cols:
            best = None
            for p in plans:
                v = p["limits"].get(c)
                if v == "bad":
                    continue
                if best is not None:
                    bv = best["limits"][c]
                    shrank = (bv is None and v is not None) or (bv is not None and v is not None and v < bv)
                    if shrank:
                        failures.append(f"limits: {c} shrinks from {best['name']} "
                                        f"({'unlimited' if bv is None else bv}) to {p['name']} ({v})")
                        continue
                best = p
            print(f"  {c}: " + ("ok" if not any(f.startswith(f'limits: {c} ') for f in failures) else "FAIL"))

    # 3 features
    if "features" in cols:
        print("\nfeatures:")
        seen = {}
        for p in plans:
            dropped = [f for f in seen if f not in p["features"]]
            if dropped:
                msg = (f"features: {p['name']} drops {', '.join(dropped)} "
                       f"(in {', '.join(sorted({seen[f] for f in dropped}))})")
                if args.allow_dropped:
                    notes.append(msg + " (allowed by --allow-dropped)")
                else:
                    failures.append(msg)
            for f in p["features"]:
                seen.setdefault(f, p["name"])
        print("  ok" if not any(f.startswith("features") for f in failures) else "  FAIL (see below)")

    # 4 annual
    if "annual" in cols:
        print("\nannual prices:")
        for p in plans:
            if p["annual"] is None or p["monthly"] is None:
                continue
            twelve = p["monthly"] * 12
            if twelve == 0:
                if p["annual"] != 0:
                    failures.append(f"annual: {p['name']} is free monthly but {money(p['annual'])} a year")
                continue
            real = (1 - p["annual"] / twelve) * 100
            line = f"  {p['name']}: {money(p['annual'])} a year vs 12 x {money(p['monthly'])} = {money(twelve)}; " \
                   f"real discount {pct(real)}"
            if p["discount"] is not None:
                line += f", stated {pct(p['discount'])}"
            print(line)
            if p["annual"] >= twelve:
                failures.append(f"annual: {p['name']} costs {money(p['annual'])} a year, not below 12 x monthly "
                                f"({money(twelve)})")
            if p["discount"] is not None and abs(p["discount"] - real) > args.tolerance:
                failures.append(f"annual: {p['name']} states {pct(p['discount'])} off but the real discount is "
                                f"{pct(real)}")

    # 5 per unit
    if args.per:
        print(f"\nmonthly price per {args.per}:")
        prev = None
        for p in plans:
            v = p["limits"].get(args.per)
            if p["monthly"] is None or v == "bad":
                continue
            if v is None:
                print(f"  {p['name']}: unlimited {args.per}, no per-unit price")
                continue
            if v == 0:
                print(f"  {p['name']}: 0 {args.per}, no per-unit price")
                continue
            unit = p["monthly"] / v
            print(f"  {p['name']}: {money(p['monthly'])} / {v} = {unit:,.4f}")
            if prev and p["monthly"] > 0 and unit > prev[1]:
                msg = (f"per unit: {p['name']} costs {unit:,.4f} per {args.per}, more than {prev[0]} "
                       f"({prev[1]:,.4f})")
                if args.per_unit_must_fall:
                    failures.append(msg)
                else:
                    notes.append(msg + " (listed; --per-unit-must-fall makes this a failure)")
            if p["monthly"] > 0:
                prev = (p["name"], unit)

    # 6 margin
    if "cost" in cols:
        print("\ngross margin (monthly price - cost) / monthly price:")
        for p in plans:
            if p["cost"] is None or p["monthly"] is None:
                continue
            if p["monthly"] == 0:
                print(f"  {p['name']}: free plan, cost {money(p['cost'])} a month per customer")
                continue
            margin = (p["monthly"] - p["cost"]) / p["monthly"] * 100
            print(f"  {p['name']}: ({money(p['monthly'])} - {money(p['cost'])}) / {money(p['monthly'])} = {pct(margin)}")
            if args.margin_floor is not None and margin < args.margin_floor:
                failures.append(f"margin: {p['name']} gross margin {pct(margin)} is below the floor "
                                f"{pct(args.margin_floor)}")
        try:
            bench = json.loads(BENCHMARKS.read_text(encoding="utf-8")).get("gross_margin_software", {})
            if bench:
                print(f"  for information only: {bench.get('source', '')} ({bench.get('value')}%, "
                      f"checked {bench.get('checked')}, verified {str(bench.get('verified')).lower()}); "
                      "this never fails the run")
        except (OSError, ValueError):
            pass

    if notes:
        print("\nnotes:")
        for n in notes:
            print(f"  {n}")
    if unreadable:
        print("\nNOT VERIFIED (could not read):")
        for u in unreadable:
            print(f"  {u}")
    if failures:
        print("\nFAIL:")
        for f in failures:
            print(f"  {f}")
    print("\nThis is arithmetic on your own price list, not pricing or financial advice.")
    if failures:
        print(f"RESULT fail: {len(failures)} problem(s); first: {failures[0]}")
        return 1
    if unreadable:
        print(f"RESULT not verified: {len(unreadable)} value(s) could not be read; checks that need them were skipped")
        return 2
    print(f"RESULT pass: {len(plans)} plans consistent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
