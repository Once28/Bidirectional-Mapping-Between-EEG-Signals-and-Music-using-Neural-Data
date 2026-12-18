#!/usr/bin/env python3
"""Reconcile stock on hand per SKU and location with its movements. Read-only.

  inventory_reconcile.py movements.csv on_hand.csv
  inventory_reconcile.py movements.csv on_hand.csv --as-of 2026-11-30 --tolerance 0.001
  inventory_reconcile.py movements.csv on_hand.csv --opening opening.csv --out recon.csv
  inventory_reconcile.py movements.csv on_hand.csv --map sku="Item code" --type-map GR=in --type-map GI=out

What it checks, per SKU and location:
  balance     opening + receipts - shipments +/- adjustments = the on-hand quantity, within --tolerance
  negative    the expected balance below zero; a stated on-hand below zero; and, when movements carry a
              date, the running balance going below zero on any day (each day's ins count before its outs)
  coverage    a SKU and location with movements but no row in the on-hand file (expected not zero), and
              an on-hand row with no opening and no movements (on hand not zero)
  duplicates  the same SKU and location listed twice in the on-hand file or with two opening rows
Not verified (never counted as fine): no opening balance (unless --zero-opening), an unreadable quantity,
a movement type it does not know, a receipt or shipment with a minus sign, mixed units for one SKU.

Movements file: one row per movement with columns for SKU, location, type and quantity (date and unit
optional). Types are read with references/movement-types.json: opening, in (receipt), out (shipment),
signed (adjustment, its own sign). Receipts and shipments are written as positive numbers.
Opening balances are rows of type opening, or a separate --opening file with SKU, location and quantity.
On-hand file: SKU, location and quantity on hand (unit cost optional: the difference is then valued).
With no location column in either file, everything is one location "(all)".
--as-of leaves out movements dated after that day and lists how many were left out.
--out writes the per SKU and location table to a NEW CSV; it refuses to overwrite a file.

Exit codes: 0 = pass, 1 = fail (a difference, negative stock, a missing count, a duplicate row),
            2 = not verified (see above) or blocked (a file missing, columns it cannot map).
The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
TYPES_FILE = HERE.parent / "references" / "movement-types.json"
ALL = "(all)"

ALIASES = {
    "sku": ["sku", "item", "item_code", "item_no", "product", "product_code", "part", "part_number", "part_no", "article", "material"],
    "location": ["location", "loc", "warehouse", "site", "store", "bin", "wh", "plant"],
    "type": ["type", "movement_type", "move_type", "txn_type", "transaction_type", "kind", "movement"],
    "qty": ["qty", "quantity", "units", "qty_moved", "amount"],
    "date": ["date", "movement_date", "txn_date", "transaction_date", "posting_date", "posted"],
    "unit": ["unit", "uom", "unit_of_measure"],
    "on_hand": ["on_hand", "qty_on_hand", "onhand", "stock", "counted", "count", "soh", "quantity", "qty", "balance"],
    "unit_cost": ["unit_cost", "cost", "unit_value", "cost_each"],
}
MOVE_COLS = ["sku", "location", "type", "qty", "date", "unit"]
OPEN_COLS = ["sku", "location", "qty", "unit"]
HAND_COLS = ["sku", "location", "on_hand", "unit", "unit_cost"]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def number(text):
    """Decimal from text; None if empty, ValueError if unreadable."""
    if text is None or str(text).strip() == "":
        return None
    s = str(text).strip().replace(",", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        v = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    if not v.is_finite():
        raise ValueError(text)
    return -v if neg else v


def fmt(d):
    if d is None:
        return "?"
    s = format(d.normalize(), "f") if d == d.to_integral() else format(d, "f")
    return "0" if s in ("-0", "0E-0") else s


def map_headers(headers, wanted, mapping):
    found = {}
    normed = {norm(h): h for h in headers}
    for canon, actual in mapping.items():
        if canon in wanted:
            if actual in headers:
                found[canon] = actual
            elif norm(actual) in normed:
                found[canon] = normed[norm(actual)]
    for canon in wanted:
        if canon in found:
            continue
        for n in ALIASES[canon]:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    return found


def read(path, wanted, mapping):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = map_headers(headers, wanted, mapping)
    out = []
    for i, row in enumerate(rows, 2):
        rec = {c: (row.get(cols[c]) or "").strip() if c in cols else None for c in wanted}
        if not any(v for v in rec.values()):
            continue
        rec["_row"] = i
        out.append(rec)
    return out, headers, cols


def load_types(extra):
    table = {}
    data = json.loads(TYPES_FILE.read_text(encoding="utf-8"))
    for entry in data["types"].values():
        for name in entry["value"]:
            table[norm(name)] = entry["direction"]
    tol = data.get("tolerance", {}).get("value", "0")
    for name, direction in extra.items():
        table[norm(name)] = direction
    return table, tol


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("movements", help="CSV of stock movements (opening, receipts, shipments, adjustments)")
    p.add_argument("on_hand", help="CSV of stock on hand per SKU and location")
    p.add_argument("--opening", help="separate CSV of opening balances (SKU, location, quantity)")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER",
                   help="name a column the script missed (repeatable); canonical: " + " ".join(ALIASES))
    p.add_argument("--type-map", action="append", default=[], metavar="NAME=DIRECTION",
                   help="read a movement type name as opening, in, out or signed (repeatable)")
    p.add_argument("--as-of", help="leave out movements dated after this day, YYYY-MM-DD")
    p.add_argument("--tolerance", help="largest difference accepted (default from references, 0)")
    p.add_argument("--zero-opening", action="store_true", help="treat a SKU and location with no opening row as opening at 0")
    p.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the dates (default %%Y-%%m-%%d)")
    p.add_argument("--out", help="write the reconciliation table to this NEW CSV (refuses to overwrite)")
    args = p.parse_args()

    mapping, types_extra = {}, {}
    for m in args.map:
        if "=" not in m or m.split("=", 1)[0].strip() not in ALIASES:
            print(f"blocked: --map {m!r} is not CANON=HEADER with CANON one of: {', '.join(ALIASES)}")
            return 2
        k, v = m.split("=", 1)
        mapping[k.strip()] = v.strip()
    for m in args.type_map:
        k, _, v = m.partition("=")
        if v.strip() not in ("opening", "in", "out", "signed"):
            print(f"blocked: --type-map {m!r} needs NAME=opening|in|out|signed")
            return 2
        types_extra[k.strip()] = v.strip()
    try:
        types, default_tol = load_types(types_extra)
    except (OSError, ValueError, KeyError) as exc:
        print(f"blocked: cannot read {TYPES_FILE}: {exc}")
        return 2
    try:
        tol = abs(Decimal(args.tolerance if args.tolerance is not None else default_tol))
    except InvalidOperation:
        print(f"blocked: --tolerance {args.tolerance!r} is not a number")
        return 2
    as_of = None
    if args.as_of:
        try:
            as_of = datetime.date.fromisoformat(args.as_of)
        except ValueError:
            print(f"blocked: --as-of {args.as_of!r} is not YYYY-MM-DD")
            return 2
    if args.out and pathlib.Path(args.out).exists():
        print(f"blocked: {args.out} exists; --out writes a new file only")
        return 2

    files = [("movements", args.movements, MOVE_COLS), ("on-hand", args.on_hand, HAND_COLS)]
    if args.opening:
        files.append(("opening", args.opening, OPEN_COLS))
    data = {}
    for label, path, wanted in files:
        path = pathlib.Path(path)
        if not path.is_file():
            print(f"blocked: the {label} file {path} does not exist")
            return 2
        try:
            data[label] = read(path, wanted, mapping)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read {path}: {exc}")
            return 2
    needs = {"movements": ["sku", "type", "qty"], "on-hand": ["sku", "on_hand"], "opening": ["sku", "qty"]}
    for label, (rows, headers, cols) in data.items():
        missing = [c for c in needs[label] if c not in cols]
        if missing:
            print(f"{label} columns seen: {', '.join(headers) or '(none)'}")
            print(f"blocked: no {', '.join(missing)} column found in the {label} file; name it with --map {missing[0]}=<header>")
            return 2
    has_loc = {label: "location" in cols for label, (_, _, cols) in data.items()}
    if len(set(has_loc.values())) > 1:
        print(f"location column found in: {', '.join(k for k, v in has_loc.items() if v)}; not in: {', '.join(k for k, v in has_loc.items() if not v)}")
        print("blocked: the files disagree on locations; add a location column or name it with --map location=<header>")
        return 2
    moves, hands = data["movements"][0], data["on-hand"][0]
    if not moves and not hands:
        print("blocked: both files are empty")
        return 2

    key = lambda r: (r["sku"], r.get("location") or ALL)
    fails, nv, warns, info = [], [], [], []
    st = {}

    def get(k):
        return st.setdefault(k, {"opening": None, "open_rows": 0, "in": Decimal(0), "out": Decimal(0), "adj": Decimal(0),
                                 "events": [], "units": set(), "nv": [], "on_hand": None, "hand_rows": 0,
                                 "cost": None, "moves": 0})

    later, undated = 0, 0
    opening_rows = list(data["opening"][0]) if "opening" in data else []
    for r in moves:
        if not r["sku"]:
            warns.append(f"movements row {r['_row']}: no SKU, row skipped")
            continue
        s = get(key(r))
        direction = types.get(norm(r["type"] or ""))
        if direction is None:
            s["nv"].append(f"movements row {r['_row']}: type {r['type']!r} is not known (add it with --type-map)")
            continue
        try:
            qty = number(r["qty"])
        except ValueError:
            s["nv"].append(f"movements row {r['_row']}: quantity {r['qty']!r} is unreadable")
            continue
        if qty is None:
            s["nv"].append(f"movements row {r['_row']}: no quantity")
            continue
        day = None
        if r.get("date"):
            try:
                day = datetime.datetime.strptime(r["date"], args.date_format).date()
            except ValueError:
                s["nv"].append(f"movements row {r['_row']}: date {r['date']!r} is unreadable")
                continue
        if as_of and day and day > as_of:
            later += 1
            continue
        if as_of and not day and direction != "opening":
            undated += 1
        if r.get("unit"):
            s["units"].add(r["unit"].lower())
        if direction == "opening":
            opening_rows.append(r)
            continue
        if direction in ("in", "out") and qty < 0:
            s["nv"].append(f"movements row {r['_row']}: {r['type']} of {fmt(qty)} has a minus sign; is it a return or a reversal?")
            continue
        s["moves"] += 1
        delta = qty if direction == "in" else -qty if direction == "out" else qty
        s["in" if direction == "in" else "out" if direction == "out" else "adj"] += qty
        s["events"].append((day, 0 if delta >= 0 else 1, r["_row"], delta))

    for r in opening_rows:
        if not r["sku"]:
            continue
        s = get(key(r))
        try:
            qty = number(r["qty"])
        except ValueError:
            s["nv"].append(f"opening row {r['_row']}: quantity {r['qty']!r} is unreadable")
            continue
        if qty is None:
            s["nv"].append(f"opening row {r['_row']}: no quantity")
            continue
        if r.get("unit"):
            s["units"].add(r["unit"].lower())
        s["open_rows"] += 1
        s["opening"] = (s["opening"] or Decimal(0)) + qty

    for r in hands:
        if not r["sku"]:
            warns.append(f"on-hand row {r['_row']}: no SKU, row skipped")
            continue
        s = get(key(r))
        s["hand_rows"] += 1
        try:
            qty = number(r["on_hand"])
            cost = number(r.get("unit_cost"))
        except ValueError as exc:
            s["nv"].append(f"on-hand row {r['_row']}: unreadable number {exc}")
            continue
        if r.get("unit"):
            s["units"].add(r["unit"].lower())
        if qty is None:
            s["nv"].append(f"on-hand row {r['_row']}: no quantity on hand")
            continue
        s["on_hand"] = (s["on_hand"] or Decimal(0)) + qty
        s["cost"] = cost if cost is not None else s["cost"]

    print(f"inventory reconcile: {len(moves)} movement rows, {len(hands)} on-hand rows, {len(st)} SKU and location pairs")
    print(f"tolerance {fmt(tol)}; types from {TYPES_FILE.name}{' plus --type-map' if types_extra else ''}; "
          f"opening {'--opening ' + args.opening if args.opening else 'rows of type opening'}"
          f"{'; missing opening read as 0' if args.zero_opening else ''}")
    if as_of:
        print(f"as of {as_of}: {later} movement row(s) dated later left out")
        if undated:
            warns.append(f"{undated} movement row(s) have no date, so --as-of could not place them; they were counted")

    table, matched, value_total = [], 0, Decimal(0)
    for (sku, loc), s in sorted(st.items()):
        tag = f"{sku} @ {loc}" if loc != ALL else sku
        row = {"sku": sku, "location": loc, "opening": s["opening"], "receipts": s["in"], "shipments": s["out"],
               "adjustments": s["adj"], "expected": None, "on_hand": s["on_hand"], "difference": None, "status": ""}
        problems, unverified = [], list(s["nv"])
        if len(s["units"]) > 1:
            unverified.append(f"mixed units {', '.join(sorted(s['units']))}; convert to one unit first")
        if s["hand_rows"] > 1:
            problems.append(f"listed {s['hand_rows']} times in the on-hand file (summed to {fmt(s['on_hand'])})")
        if s["open_rows"] > 1:
            problems.append(f"{s['open_rows']} opening rows (summed to {fmt(s['opening'])})")
        if s["opening"] is None and not (s["moves"] == 0 and s["on_hand"] in (None, Decimal(0)) and not s["nv"]):
            if args.zero_opening:
                s["opening"] = Decimal(0)
                row["opening"] = s["opening"]
            elif s["moves"] == 0 and s["on_hand"] is not None:
                problems.append(f"on hand {fmt(s['on_hand'])} with no opening balance and no movements")
            else:
                unverified.append("no opening balance (give one, or --zero-opening if it truly started at 0)")
        if not unverified and s["opening"] is not None:
            expected = s["opening"] + s["in"] - s["out"] + s["adj"]
            row["expected"] = expected
            if expected < 0:
                problems.append(f"NEGATIVE expected stock {fmt(expected)} (opening {fmt(s['opening'])} + in {fmt(s['in'])} "
                                f"- out {fmt(s['out'])} + adj {fmt(s['adj'])})")
            if s["events"] and all(e[0] for e in s["events"]):
                bal, low = s["opening"], None
                for day, _, rown, delta in sorted(s["events"]):
                    bal += delta
                    if bal < 0 and (low is None or bal < low[1]):
                        low = (day, bal, rown)
                if low and expected >= 0:
                    problems.append(f"NEGATIVE running stock {fmt(low[1])} on {low[0]} (movements row {low[2]}) before later receipts")
            elif s["events"]:
                warns.append(f"{tag}: some movements have no date, so the running balance was not checked")
            if s["on_hand"] is None:
                if expected != 0:
                    problems.append(f"expected {fmt(expected)} but not in the on-hand file")
            else:
                diff = s["on_hand"] - expected
                row["difference"] = diff
                if s["on_hand"] < 0:
                    problems.append(f"NEGATIVE on hand {fmt(s['on_hand'])} in the on-hand file")
                if abs(diff) > tol:
                    val = f", value {(diff * s['cost']).quantize(Decimal('0.01'))}" if s["cost"] is not None else ""
                    if s["cost"] is not None:
                        value_total += (diff * s["cost"]).quantize(Decimal("0.01"))
                    problems.append(f"DIFFERENCE {'+' if diff > 0 else ''}{fmt(diff)}: on hand {fmt(s['on_hand'])}, "
                                    f"expected {fmt(expected)} (opening {fmt(s['opening'])} + in {fmt(s['in'])} "
                                    f"- out {fmt(s['out'])} + adj {fmt(s['adj'])}){val}")
                elif diff:
                    info.append(f"{tag}: difference {fmt(diff)} within tolerance {fmt(tol)}")
        if problems:
            fails.append(f"{tag}: " + "; ".join(problems))
            row["status"] = "fail"
        if unverified:
            nv.append(f"{tag}: " + "; ".join(unverified))
            row["status"] = row["status"] or "not verified"
        if not problems and not unverified:
            matched += 1
            row["status"] = "ok"
        table.append(row)

    for line in fails:
        print(f"FAIL {line}")
    for line in nv:
        print(f"NOT VERIFIED {line}")
    for line in warns:
        print(f"WARN {line}")
    for line in info:
        print(f"INFO {line}")
    print(f"{matched} of {len(st)} SKU and location pairs reconcile")
    if value_total:
        print(f"net value of differences (where unit cost given): {value_total}")

    if args.out:
        out = pathlib.Path(args.out)
        try:
            with open(out, "x", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(table[0]) if table else ["sku"])
                w.writeheader()
                for row in table:
                    w.writerow({k: fmt(v) if isinstance(v, Decimal) else ("" if v is None else v) for k, v in row.items()})
            print(f"wrote {out}")
        except FileExistsError:
            print(f"blocked: {out} exists; --out writes a new file only")
            return 2
        except OSError as exc:
            warns.append(f"could not write {out}: {exc}")
            print(f"WARN could not write {out}: {exc}")

    if fails:
        print(f"RESULT fail: {len(fails)} SKU and location pair(s) with a difference, negative stock or a missing count")
        return 1
    if nv:
        print(f"RESULT not verified: {len(nv)} SKU and location pair(s) could not be reconciled")
        return 2
    if not st:
        print("blocked: no row in either file has a SKU, so nothing was reconciled")
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
