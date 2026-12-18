#!/usr/bin/env python3
"""Supplier lead times from purchase order lines: order to receipt in calendar days, against the promised date. Read-only.

  lead_time_report.py orders.csv
  lead_time_report.py orders.csv --target 90 --grace 1 --as-of 2026-12-10
  lead_time_report.py orders.csv --map supplier="Vendor Name" --map receipt_date="GRN Date"
  lead_time_report.py orders.csv --out summary.csv        writes a NEW per-supplier CSV; refuses to overwrite

Input: a CSV with one row per order line (or per delivery). Columns are found by common names;
--map canonical=header (repeatable) names a column the script missed. Canonical names:
  supplier order_date receipt_date promised_date po line qty
supplier, order_date and receipt_date are needed. Without promised_date nothing is said about on time.

What it checks, per row:
  dates       order date readable; receipt and promised dates readable when present
  order       receipt date not before the order date; promised date not before the order date
  duplicates  the same po (and line, when there is a line column) received twice on the same date
  open        rows with no receipt date are open orders; past the promised date on --as-of they are listed
Per supplier, over received rows:
  lead time   receipt date - order date in calendar days: count, average, median, min, max, standard deviation
  on time     receipt date <= promised date + --grace days, as a percent of rows with a promised date
  outliers    lead times outside Tukey's fences (quartiles -/+ factor x IQR), only for suppliers with at least
              the minimum number of receipts in references/thresholds.json
  target      with --target, a supplier whose on-time percent is below it fails the check

Exit codes: 0 = pass (dates in order, no duplicates, every supplier at or above --target if given)
            1 = fail (receipt or promise before the order, a duplicate receipt, a supplier below --target)
            2 = not verified (a date that cannot be read, received rows with no promised date)
                or blocked (no file, no rows, columns it cannot map, an output file that exists).
The last line printed is the result. Outliers and overdue open orders are listed but do not fail the check.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import statistics
import sys
from decimal import Decimal, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
THRESHOLDS = HERE.parent / "references" / "thresholds.json"

ALIASES = {
    "supplier": ["supplier", "vendor", "supplier_name", "vendor_name", "supplier_id", "vendor_id"],
    "order_date": ["order_date", "po_date", "ordered", "ordered_on", "date_ordered", "order_placed"],
    "receipt_date": ["receipt_date", "received_date", "received", "received_on", "date_received", "grn_date",
                     "delivery_date", "delivered"],
    "promised_date": ["promised_date", "promise_date", "promised", "due_date", "expected_date", "confirmed_date",
                      "need_by", "need_by_date"],
    "po": ["po", "po_number", "po_no", "order", "order_number", "order_id", "purchase_order"],
    "line": ["line", "po_line", "line_no", "line_number"],
    "qty": ["qty", "quantity", "received_qty", "units"],
}
NEEDED = ["supplier", "order_date", "receipt_date"]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")


def one(x, places="0.1"):
    return str(Decimal(str(x)).quantize(Decimal(places), ROUND_HALF_UP))


def load_thresholds():
    try:
        data = json.loads(THRESHOLDS.read_text())
        return (int(data["grace_days"]["value"]), Decimal(str(data["outlier_iqr_factor"]["value"])),
                int(data["min_receipts_for_outliers"]["value"]))
    except (OSError, ValueError, KeyError, TypeError):
        return 0, Decimal("1.5"), 4


def map_headers(headers, mapping):
    by_norm = {norm(h): h for h in headers}
    cols = {}
    for canon, names in ALIASES.items():
        for n in names:
            if n in by_norm:
                cols[canon] = by_norm[n]
                break
    for canon, actual in mapping.items():
        cols[canon] = actual
    return cols


def parse_date(text, fmt):
    text = (text or "").strip()
    if not text:
        return None, False
    try:
        return datetime.datetime.strptime(text, fmt).date(), False
    except ValueError:
        return None, True


def pct_arg(text):
    try:
        v = Decimal(text.rstrip("%"))
    except ArithmeticError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a percent")
    if not v.is_finite() or v < 0 or v > 100:
        raise argparse.ArgumentTypeError(f"{text!r} is not between 0 and 100")
    return v


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("orders", type=pathlib.Path, help="CSV of purchase order lines")
    ap.add_argument("--map", action="append", default=[], metavar="canonical=header")
    ap.add_argument("--target", type=pct_arg, help="on-time percent each supplier needs, e.g. 90")
    ap.add_argument("--grace", type=int, help="days after the promised date still counted on time")
    ap.add_argument("--as-of", help="date for open orders, YYYY-MM-DD (default today)")
    ap.add_argument("--date-format", default="%Y-%m-%d")
    ap.add_argument("--out", type=pathlib.Path, help="write the per-supplier summary to this NEW CSV file")
    args = ap.parse_args()

    grace, factor, min_n = load_thresholds()
    print(f"thresholds: grace {grace} days, outlier factor {factor} x IQR, outliers from {min_n} receipts "
          f"(references/thresholds.json, unverified mstack defaults)")
    if args.grace is not None:
        if args.grace < 0:
            print(f"blocked: --grace {args.grace} is negative; give 0 or more days")
            return 2
        grace = args.grace
        print(f"grace set by --grace: {grace} days")

    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not canonical=header")
            return 2
        k, v = m.split("=", 1)
        if k not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of {' '.join(ALIASES)}")
            return 2
        mapping[k] = v
    if args.out and args.out.exists():
        print(f"blocked: {args.out} exists; the report never overwrites a file, give a new name")
        return 2
    if not args.orders.is_file():
        print(f"blocked: {args.orders} does not exist or is not a file")
        return 2
    try:
        asof = (datetime.date.fromisoformat(args.as_of) if args.as_of else datetime.date.today())
    except ValueError:
        print(f"blocked: --as-of {args.as_of!r} is not YYYY-MM-DD")
        return 2

    try:
        with open(args.orders, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        print(f"blocked: cannot read {args.orders}: {e}")
        return 2
    if not rows:
        print(f"blocked: no order rows in {args.orders}")
        return 2
    cols = map_headers(headers, mapping)
    missing = [c for c in NEEDED if c not in cols or cols[c] not in headers]
    if missing:
        print(f"columns seen: {', '.join(headers)}")
        print("name them with " + " ".join(f'--map {c}="<header>"' for c in missing))
        print(f"blocked: no column for {', '.join(missing)}")
        return 2
    has_promise = "promised_date" in cols and cols["promised_date"] in headers
    print(f"read {len(rows)} rows from {args.orders}; columns used: "
          + ", ".join(f"{k}={v}" for k, v in cols.items() if v in headers))
    print(f"lead time = receipt date - order date, calendar days; open orders judged as of {asof}")
    if not has_promise:
        print("no promised date column: on time is not computed")

    fails, notver, warns, info = [], [], [], []
    seen = {}
    per = {}
    opened = 0

    def get(r, k):
        return (r.get(cols[k]) or "").strip() if k in cols and cols[k] in headers else ""

    for i, r in enumerate(rows, start=2):
        sup = get(r, "supplier")
        po = get(r, "po")
        line = get(r, "line")
        ref = f"row {i}" + (f" ({po}{'/' + line if line else ''})" if po else "")
        if not sup:
            notver.append(f"{ref}: no supplier")
            continue
        od, obad = parse_date(get(r, "order_date"), args.date_format)
        rd, rbad = parse_date(get(r, "receipt_date"), args.date_format)
        pd, pbad = parse_date(get(r, "promised_date"), args.date_format) if has_promise else (None, False)
        if od is None:
            notver.append(f"{ref} {sup}: order date {'unreadable' if obad else 'missing'} "
                          f"{get(r, 'order_date')!r}".rstrip())
            continue
        if rbad:
            notver.append(f"{ref} {sup}: receipt date unreadable {get(r, 'receipt_date')!r}")
            continue
        if pbad:
            notver.append(f"{ref} {sup}: promised date unreadable {get(r, 'promised_date')!r}")
            pd = None
        if pd and pd < od:
            fails.append(f"{ref} {sup}: promised {pd} is before the order date {od}")
        if rd is None:
            opened += 1
            if pd and pd < asof:
                info.append(f"{ref} {sup}: open, promised {pd}, {(asof - pd).days} days overdue on {asof}")
            continue
        if rd < od:
            fails.append(f"{ref} {sup}: received {rd} before it was ordered {od}")
            continue
        if po:
            key = (sup, po, line, rd)
            if key in seen:
                fails.append(f"{ref} {sup}: duplicate receipt of {po}{'/' + line if line else ''} on {rd} "
                             f"(also row {seen[key]})")
                continue
            seen[key] = i
        s = per.setdefault(sup, {"days": [], "ontime": 0, "promised": 0, "late": [], "refs": []})
        days = (rd - od).days
        s["days"].append(days)
        s["refs"].append((ref, days))
        if pd:
            s["promised"] += 1
            if rd <= pd + datetime.timedelta(days=grace):
                s["ontime"] += 1
            else:
                late = (rd - pd).days
                s["late"].append(f"{ref} {late} day{'s' if late != 1 else ''} late")
        elif has_promise and not pbad:
            notver.append(f"{ref} {sup}: received but no promised date; on time not checked")

    summary = []
    if per:
        print("\nsupplier | received | on time | avg days | median | min | max | std dev")
    for sup in sorted(per):
        s = per[sup]
        d = s["days"]
        pct = (Decimal(s["ontime"]) * 100 / Decimal(s["promised"])) if s["promised"] else None
        sd = statistics.stdev(d) if len(d) > 1 else 0
        pct_txt = f"{one(pct)}% ({s['ontime']} of {s['promised']})" if pct is not None else "not computed"
        print(f"{sup} | {len(d)} | {pct_txt} | {one(statistics.mean(d))} | {one(statistics.median(d))} | "
              f"{min(d)} | {max(d)} | {one(sd)}")
        summary.append({"supplier": sup, "received": len(d), "on_time_percent": one(pct) if pct is not None else "",
                        "on_time": s["ontime"], "with_promise": s["promised"], "avg_days": one(statistics.mean(d)),
                        "median_days": one(statistics.median(d)), "min_days": min(d), "max_days": max(d),
                        "std_dev_days": one(sd)})
        for late in s["late"]:
            print(f"  late: {late}")
        if args.target is not None and pct is not None and pct < args.target:
            fails.append(f"{sup}: on time {one(pct)}% is below the target {args.target}%")
        if len(d) >= min_n:
            q1, _, q3 = statistics.quantiles(d, n=4, method="inclusive")
            iqr = Decimal(str(q3)) - Decimal(str(q1))
            lo, hi = Decimal(str(q1)) - factor * iqr, Decimal(str(q3)) + factor * iqr
            for ref, days in s["refs"]:
                if days < lo or days > hi:
                    info.append(f"OUTLIER {sup} {ref}: {days} days (usual range {one(lo)} to {one(hi)})")
        else:
            warns.append(f"{sup}: {len(d)} receipts, fewer than {min_n}; outliers not computed")

    if opened:
        print(f"\nopen orders (no receipt date): {opened}")
    for x in info:
        print(x)
    for w in warns:
        print(f"WARN {w}")
    for n in notver:
        print(f"NOT VERIFIED {n}")
    for f in fails:
        print(f"FAIL {f}")

    if args.out and summary:
        try:
            with open(args.out, "x", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(summary[0].keys()))
                w.writeheader()
                w.writerows(summary)
            print(f"summary written to {args.out} (new file)")
        except OSError as e:
            print(f"blocked: cannot write {args.out}: {e}")
            return 2

    received = sum(len(s["days"]) for s in per.values())
    print(f"\nchecked {len(rows)} rows: {received} received across {len(per)} suppliers, {opened} open, "
          f"{len(fails)} failures, {len(notver)} not verified")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s), first: {fails[0]}")
        return 1
    if not per and not notver:
        print("RESULT not verified: no received rows, so no lead time could be computed")
        return 2
    if notver or not has_promise:
        what = f"{len(notver)} row(s) could not be checked" if notver else "no promised dates, on time not computed"
        print(f"RESULT not verified: {what}")
        return 2
    print(f"RESULT pass: lead times for {len(per)} suppliers, dates in order"
          + (f", every supplier at or above {args.target}% on time" if args.target is not None else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
