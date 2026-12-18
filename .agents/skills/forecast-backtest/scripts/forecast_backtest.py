#!/usr/bin/env python3
"""Score a demand forecast against held-back actuals: MAPE, weighted MAPE and bias per SKU and region. Read-only.

  forecast_backtest.py forecast.csv actuals.csv          forecast in one file, actuals in the other
  forecast_backtest.py backtest.csv                      one file with both a forecast and an actual column
  forecast_backtest.py forecast.csv actuals.csv --max-wmape 25 --max-bias 5 --top 10
  forecast_backtest.py forecast.csv actuals.csv --map sku="Item code" --map actual="Units sold"
  forecast_backtest.py forecast.csv actuals.csv --out scores.csv     new file; refuses to overwrite

Rows are matched on sku + region + period (region is optional: without a region column every row is in
region "all", and the output says so). Periods are compared as text after trimming, so 2026-W01 and
2026-01 both work, but both files need the same spelling.

What it works out, per SKU and region and overall:
  MAPE        mean of |forecast - actual| / |actual| over periods whose actual is not zero (in per cent)
  WMAPE       sum |forecast - actual| / sum |actual| (in per cent); the headline number, weighted by volume
  bias        (sum forecast - sum actual) / sum actual (in per cent); above 0 = over-forecast
What fails (limits from references/thresholds.json, or the flags):
  overall WMAPE above --max-wmape; overall |bias| above --max-bias
  an item whose WMAPE is above --max-item-wmape, or whose |bias| is above --max-item-bias
  an actual with no forecast for that sku, region and period (a forecast that left out something that sold)
What is not verified (excluded from the scores and listed):
  a forecast period with no actual (missing or empty), an unreadable number, an item whose actuals are all zero
The worst items (largest absolute error) are listed whatever the result.
Blocked: a file that does not exist, no rows, a column it cannot map, the same sku/region/period twice in a file.

Exit codes: 0 = pass, 1 = fail, 2 = not verified or blocked. The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
THRESHOLDS = HERE.parent / "references" / "thresholds.json"

ALIASES = {
    "sku": ["sku", "item", "item_id", "item_code", "product", "product_id", "product_code", "material", "gtin", "upc"],
    "region": ["region", "location", "market", "store", "dc", "warehouse", "country", "area"],
    "period": ["period", "week", "month", "date", "period_start", "week_start", "fiscal_period"],
    "forecast": ["forecast", "fcst", "forecast_qty", "forecast_units", "prediction", "predicted", "plan_qty"],
    "actual": ["actual", "actuals", "actual_qty", "actual_units", "sales", "units_sold", "sold", "demand", "shipments"],
}
CANON = list(ALIASES)
HUNDRED = Decimal(100)


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def number(text):
    """None if empty, ValueError if unreadable."""
    if text is None:
        return None
    s = str(text).strip().replace(",", "").replace(" ", "")
    if s == "":
        return None
    try:
        v = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    if not v.is_finite():
        raise ValueError(text)
    return v


def pct(d):
    return d.quantize(Decimal("0.1"), ROUND_HALF_UP)


def blocked(msg):
    print(f"blocked: {msg}")
    return 2


def load_limits(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    out, unverified = {}, []
    for key in ("max_wmape", "max_bias", "max_item_wmape", "max_item_bias", "top"):
        entry = data.get(key)
        if isinstance(entry, dict):
            out[key] = Decimal(str(entry["value"]))
            if not entry.get("verified", False):
                unverified.append(key)
        elif entry is not None:
            out[key] = Decimal(str(entry))
    return out, unverified


def read_table(path, mapping, need):
    """Return (rows as dicts of canonical fields, column map, error)."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (UnicodeDecodeError, csv.Error) as exc:
        return None, None, f"{path.name} is not a readable UTF-8 CSV ({exc.__class__.__name__}); export it again as CSV UTF-8"
    cols = {}
    by_norm = {norm(h): h for h in headers}
    for canon in CANON:
        if canon in mapping:
            if mapping[canon] not in headers:
                return None, None, f"--map {canon}={mapping[canon]!r}: no such column in {path.name}"
            cols[canon] = mapping[canon]
            continue
        for alias in ALIASES[canon]:
            if alias in by_norm:
                cols[canon] = by_norm[alias]
                break
    missing = [c for c in need if c not in cols]
    if missing:
        return None, None, (f"{path.name}: no column for {', '.join(missing)}; columns seen: {', '.join(headers)}. "
                            f"Name it with --map, for example --map {missing[0]}=\"<header>\"")
    return rows, cols, None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("forecast", type=pathlib.Path, help="forecast CSV, or one CSV with forecast and actual columns")
    ap.add_argument("actuals", type=pathlib.Path, nargs="?", help="actuals CSV (held back from the forecast)")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER",
                    help=f"name a column the script missed; canonical names: {' '.join(CANON)}")
    ap.add_argument("--thresholds", type=pathlib.Path, default=THRESHOLDS, help="limits file (default: references/thresholds.json)")
    ap.add_argument("--max-wmape", type=Decimal, help="overall WMAPE limit, per cent")
    ap.add_argument("--max-bias", type=Decimal, help="overall |bias| limit, per cent")
    ap.add_argument("--max-item-wmape", type=Decimal, help="per item WMAPE limit, per cent")
    ap.add_argument("--max-item-bias", type=Decimal, help="per item |bias| limit, per cent")
    ap.add_argument("--top", type=int, help="how many worst items to list")
    ap.add_argument("--out", type=pathlib.Path, help="write per item scores to this NEW CSV (refuses to overwrite)")
    args = ap.parse_args()

    mapping = {}
    for m in args.map:
        if "=" not in m:
            return blocked(f"--map {m!r} is not CANON=HEADER")
        k, v = m.split("=", 1)
        k = k.strip()
        if k not in CANON:
            return blocked(f"--map {k!r} is not a canonical name; use one of {', '.join(CANON)}")
        mapping[k] = v.strip()

    for p in [args.forecast] + ([args.actuals] if args.actuals else []):
        if not p.is_file():
            return blocked(f"{p} does not exist or is not a file")
    if args.out and args.out.exists():
        return blocked(f"--out {args.out} exists; pick a new file name (this script never overwrites)")
    if not args.thresholds.is_file():
        return blocked(f"thresholds file {args.thresholds} not found")
    try:
        limits, unverified_limits = load_limits(args.thresholds)
    except (ValueError, KeyError, InvalidOperation) as exc:
        return blocked(f"thresholds file {args.thresholds} is not readable: {exc}")
    for key in ("max_wmape", "max_bias", "max_item_wmape", "max_item_bias"):
        flag = getattr(args, key)
        if flag is not None:
            limits[key] = flag
            if key in unverified_limits:
                unverified_limits.remove(key)
        if key not in limits:
            return blocked(f"no limit for {key}: add it to the thresholds file or pass --{key.replace('_', '-')}")
    top = args.top if args.top is not None else int(limits.get("top", 5))

    single = args.actuals is None
    need = ["sku", "period", "forecast"] + (["actual"] if single else [])
    frows, fcols, err = read_table(args.forecast, mapping, need)
    if err:
        return blocked(err)
    if single:
        arows, acols = frows, fcols
    else:
        arows, acols, err = read_table(args.actuals, mapping, ["sku", "period", "actual"])
        if err:
            return blocked(err)
    if not frows:
        return blocked(f"{args.forecast.name} has no rows")
    if not arows:
        return blocked(f"{args.actuals.name} has no rows")

    has_region = "region" in fcols and "region" in acols
    print(f"forecast file: {args.forecast}" + ("" if single else f"\nactuals file: {args.actuals}"))
    print("columns used: " + ", ".join(f"{c}={fcols[c]!r}" for c in fcols)
          + ("" if single else "; actuals: " + ", ".join(f"{c}={acols[c]!r}" for c in acols)))
    if not has_region:
        if single or ("region" not in fcols and "region" not in acols):
            print("note: no region column in " + ("the file" if single else "either file") + "; every row is in region 'all'")
        else:
            only = args.forecast.name if "region" in fcols else args.actuals.name
            print(f"note: only {only} has a region column, so regions are ignored and every row is in region 'all'; "
                  "add a region column to the other file to score by region")

    def key(row, cols):
        region = (row.get(cols["region"]) or "").strip() if has_region else "all"
        return ((row.get(cols["sku"]) or "").strip(), region or "(blank)", (row.get(cols["period"]) or "").strip())

    fails, unverified, warns = [], [], []

    def collect(rows, cols, field, label):
        out, dups = {}, []
        for i, row in enumerate(rows, start=2):
            k = key(row, cols)
            raw = row.get(cols[field])
            try:
                v = number(raw)
            except ValueError:
                unverified.append(f"{label} row {i} ({'/'.join(k)}): unreadable {field} {raw!r}")
                v = "bad"
            if k in out:
                dups.append(f"{'/'.join(k)} (row {i})")
            out[k] = v
        return out, dups

    fc, fdup = collect(frows, fcols, "forecast", args.forecast.name)
    ac, adup = collect(arows, acols, "actual", args.forecast.name if single else args.actuals.name)
    if fdup or adup:
        which = (f"forecast: {', '.join(fdup[:5])}" if fdup else "") + ("; " if fdup and adup else "") + \
                (f"actuals: {', '.join(adup[:5])}" if adup else "")
        return blocked(f"the same sku/region/period appears twice ({which}); sum or remove the duplicates first")

    missing_actual = []
    for k, f in fc.items():
        a = ac.get(k)
        if f is None and single and a is None:
            continue
        if a is None and f not in (None, "bad"):
            missing_actual.append(k)
    for k in missing_actual:
        unverified.append(f"{k[0]} / {k[1]} period {k[2]}: forecast {fc[k]} has no actual; period left out of the scores")
    for k, a in ac.items():
        if a in (None, "bad"):
            continue
        if k not in fc or fc[k] is None:
            fails.append(f"{k[0]} / {k[1]} period {k[2]}: actual {a} has no forecast")

    items = {}
    for k, f in fc.items():
        a = ac.get(k)
        if f in (None, "bad") or a in (None, "bad"):
            continue
        it = items.setdefault((k[0], k[1]), {"f": Decimal(0), "a": Decimal(0), "abs": Decimal(0), "ape": [], "n": 0,
                                               "zero": 0, "periods": []})
        it["f"] += f
        it["a"] += a
        it["abs"] += abs(f - a)
        it["n"] += 1
        it["periods"].append(k[2])
        if a == 0:
            it["zero"] += 1
        else:
            it["ape"].append(abs(f - a) / abs(a) * HUNDRED)

    if not items:
        for x in unverified:
            print(f"NOT VERIFIED {x}")
        for x in fails:
            print(f"FAIL {x}")
        print("RESULT not verified: no sku/region/period has both a forecast and an actual, so nothing could be scored")
        return 2

    scored = []
    tot_f = tot_a = tot_abs = Decimal(0)
    all_ape = []
    for (sku, region), it in sorted(items.items()):
        tot_f += it["f"]
        tot_a += it["a"]
        tot_abs += it["abs"]
        all_ape += it["ape"]
        if it["a"] == 0:
            unverified.append(f"{sku} / {region}: all {it['n']} actuals are zero (forecast {it['f']}); "
                              "percent errors are undefined")
            scored.append((sku, region, it, None, None, None))
            continue
        wmape = it["abs"] / abs(it["a"]) * HUNDRED
        bias = (it["f"] - it["a"]) / abs(it["a"]) * HUNDRED
        mape = sum(it["ape"]) / len(it["ape"]) if it["ape"] else None
        if it["zero"]:
            warns.append(f"{sku} / {region}: {it['zero']} period(s) with zero actual left out of MAPE (kept in WMAPE)")
        scored.append((sku, region, it, mape, wmape, bias))
        if wmape > limits["max_item_wmape"]:
            fails.append(f"{sku} / {region}: WMAPE {pct(wmape)}% is above the item limit {limits['max_item_wmape']}%")
        if abs(bias) > limits["max_item_bias"]:
            side = "over" if bias > 0 else "under"
            fails.append(f"{sku} / {region}: bias {pct(bias):+}% ({side}-forecast) is beyond the item limit "
                         f"{limits['max_item_bias']}%")

    periods = sorted({p for it in items.values() for p in it["periods"]})
    print(f"scored: {len(items)} sku/region item(s), {sum(it['n'] for it in items.values())} item-periods, "
          f"periods {periods[0]} to {periods[-1]}")
    print(f"limits: overall WMAPE {limits['max_wmape']}%, overall |bias| {limits['max_bias']}%, "
          f"item WMAPE {limits['max_item_wmape']}%, item |bias| {limits['max_item_bias']}%")
    if unverified_limits:
        print(f"note: limits {', '.join(unverified_limits)} are mstack defaults (verified false), not an industry "
              "standard; set your own with the flags or a thresholds file")

    print(f"{'sku':<16} {'region':<10} {'n':>3} {'forecast':>10} {'actual':>10} {'MAPE%':>7} {'WMAPE%':>7} {'bias%':>7}")
    for sku, region, it, mape, wmape, bias in scored:
        fmt = lambda d: "n/a" if d is None else str(pct(d))
        print(f"{sku:<16} {region:<10} {it['n']:>3} {str(it['f']):>10} {str(it['a']):>10} {fmt(mape):>7} "
              f"{fmt(wmape):>7} {('n/a' if bias is None else f'{pct(bias):+}'):>7}")

    if tot_a == 0:
        unverified.append("overall: every actual is zero; WMAPE and bias are undefined")
    else:
        o_wmape = tot_abs / abs(tot_a) * HUNDRED
        o_bias = (tot_f - tot_a) / abs(tot_a) * HUNDRED
        o_mape = sum(all_ape) / len(all_ape) if all_ape else None
        print(f"overall: MAPE {'n/a' if o_mape is None else pct(o_mape)}%, WMAPE {pct(o_wmape)}%, "
              f"bias {pct(o_bias):+}% (forecast {tot_f}, actual {tot_a})")
        if o_wmape > limits["max_wmape"]:
            fails.insert(0, f"overall WMAPE {pct(o_wmape)}% is above the limit {limits['max_wmape']}%")
        if abs(o_bias) > limits["max_bias"]:
            fails.insert(0, f"overall bias {pct(o_bias):+}% is beyond the limit {limits['max_bias']}%")

    worst = sorted(scored, key=lambda s: s[2]["abs"], reverse=True)[:max(top, 0)]
    print(f"worst {len(worst)} item(s) by absolute error:")
    for sku, region, it, mape, wmape, bias in worst:
        print(f"  WORST {sku} / {region}: abs error {it['abs']}"
              + ("" if wmape is None else f", WMAPE {pct(wmape)}%, bias {pct(bias):+}%"))

    if args.out:
        with open(args.out, "x", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["sku", "region", "periods", "forecast", "actual", "abs_error", "mape_pct", "wmape_pct", "bias_pct"])
            for sku, region, it, mape, wmape, bias in scored:
                w.writerow([sku, region, it["n"], it["f"], it["a"], it["abs"],
                            "" if mape is None else pct(mape), "" if wmape is None else pct(wmape),
                            "" if bias is None else pct(bias)])
        print(f"wrote per item scores to {args.out} (new file)")

    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) or period(s) could not be scored; they are not a pass")
        return 2
    print(f"RESULT pass: {len(items)} item(s) within the WMAPE and bias limits")
    return 0


if __name__ == "__main__":
    sys.exit(main())
