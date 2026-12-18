#!/usr/bin/env python3
"""Trace every lot backwards to supplier lots and forwards to customers through receipt, production and shipment
records, and list the broken links. Read-only.

  lot_trace.py records/                      a folder with receipts*.csv, production*.csv, shipments*.csv
                                             (and on_hand*.csv if there is one)
  lot_trace.py --receipts r.csv --production p.csv --shipments s.csv [--on-hand stock.csv]
  lot_trace.py records/ --lot L-2001         show one lot's chain back to suppliers and on to customers,
                                             and check only the lots in that chain
  lot_trace.py records/ --out trace.json     also write the chain of every lot to a NEW file
  lot_trace.py records/ --map lot="Batch #" --map customer="Sold to"

Records (one row each):
  receipts    lot, supplier, supplier_lot [, qty, date]      a lot that came in from a supplier
  production  lot, input_lot [, qty, output_qty, date]       one row per input lot used to make an output lot;
                                                             qty = amount of the input used, output_qty = amount made
  shipments   lot, customer [, qty, date, shipment]          a lot that went out to a customer
  on_hand     lot [, qty]                                    lots still in stock

What it checks:
  broken link    a production input or a shipment names a lot that has no receipt and no production record;
                 a production row with no input lot; a receipt with no supplier or supplier lot;
                 a shipment with no customer
  no origin      a lot whose chain back does not end at a supplier lot on every branch
  no destination a lot that was neither shipped nor used in production. Listed as a warning; when an on-hand file
                 is given (--on-hand, or on_hand*.csv in the folder), a lot that is also not on hand fails
  cycle          a lot that is made, directly or through other lots, from itself
  out before in  a lot shipped or used before the date it was received or made
  over-use       more of a lot shipped and used than was received or made (when qty columns exist), beyond
                 --tolerance
  two origins    a lot both received and produced, or received from two suppliers (a warning)

It checks that the records link up. It does not check them against a traceability rule set (for example
FDA FSMA section 204 or EU Regulation 178/2002), and it is not legal or regulatory advice.

Column names are found by common aliases (references/trace-fields.json); --map canonical=header (repeatable)
names one it missed. Canonical names: lot supplier supplier_lot input_lot customer qty output_qty date shipment.
Dates are YYYY-MM-DD unless --date-format is given. Quantities are read as decimals.

Exit codes: 0 = pass, 1 = fail (a broken link, no origin, cycle, out before in, over-use, or a dead end when
            an on-hand file is given), 2 = not verified (an unreadable date or quantity, or a blank quantity) or blocked (no records,
            columns it cannot map, an unknown --lot, an --out file that exists). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
FIELDS_FILE = HERE.parent / "references" / "trace-fields.json"
CANON = ["lot", "supplier", "supplier_lot", "input_lot", "customer", "qty", "output_qty", "date", "shipment"]
KINDS = ["receipts", "production", "shipments", "on_hand"]
PREFIX = {"receipts": ("receipt", "receiving", "goods_in", "grn"), "production": ("production", "batch_record", "make"),
          "shipments": ("shipment", "dispatch", "goods_out", "deliver"), "on_hand": ("on_hand", "onhand", "stock")}


def norm(h):
    return "".join(c if c.isalnum() else "_" for c in (h or "").strip().lower()).strip("_")


def load_fields():
    data = json.loads(FIELDS_FILE.read_text(encoding="utf-8"))
    return {k: v["value"] for k, v in data["files"].items()}, data["aliases"]["value"]


def find_files(folder):
    found = {}
    for path in sorted(folder.glob("*.csv")):
        n = norm(path.stem)
        for kind in KINDS:
            if n.startswith(PREFIX[kind]) and kind not in found:
                found[kind] = path
    return found


def read_rows(path, kind, required, aliases, mapping):
    """Return (rows as canonical dicts, None) or (None, blocked message)."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            raw = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return None, f"cannot read {path}: {exc}"
    by_norm = {norm(h): h for h in headers}
    col = {}
    for canon in CANON:
        if canon in mapping:
            if mapping[canon] in headers:
                col[canon] = mapping[canon]
            continue
        names = list(aliases.get(canon, []))
        if kind == "production" and canon == "lot":
            names = ["output_lot", "product_lot"] + names
        for a in names:
            if a in by_norm:
                col[canon] = by_norm[a]
                break
    if kind == "production" and col.get("lot") == col.get("input_lot"):
        col.pop("lot", None)
    missing = [r for r in required if r not in col]
    if missing:
        hint = " ".join(f'--map {m}="<header>"' for m in missing)
        return None, (f"{path.name}: no column for {', '.join(missing)}; columns seen: {', '.join(headers) or '(none)'}."
                      f" Name it with {hint}")
    rows = []
    for i, r in enumerate(raw, start=2):
        row = {c: (r.get(h) or "").strip() for c, h in col.items()}
        row["_where"] = f"{path.name} row {i}"
        if any(v for k, v in row.items() if not k.startswith("_")):
            rows.append(row)
    return rows, None


def parse_qty(text):
    try:
        return Decimal(text.replace(",", ""))
    except (InvalidOperation, AttributeError):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", nargs="?", type=pathlib.Path, help="folder holding receipts, production, shipments CSVs")
    parser.add_argument("--receipts", type=pathlib.Path, help="receipts CSV (overrides the folder)")
    parser.add_argument("--production", type=pathlib.Path, help="production CSV (overrides the folder)")
    parser.add_argument("--shipments", type=pathlib.Path, help="shipments CSV (overrides the folder)")
    parser.add_argument("--on-hand", type=pathlib.Path, help="CSV of lots still in stock")
    parser.add_argument("--lot", help="trace this lot and check only the lots in its chain")
    parser.add_argument("--map", action="append", default=[], help="canonical=header, repeatable")
    parser.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the dates (default %%Y-%%m-%%d)")
    parser.add_argument("--tolerance", default="0", help="quantity a lot may be over-used by before it fails (default 0)")
    parser.add_argument("--out", type=pathlib.Path, help="write every lot's chain as JSON to this NEW file")
    args = parser.parse_args()

    required, aliases = load_fields()
    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = m.split("=", 1)
        if k.strip() not in CANON:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(CANON)}")
            return 2
        mapping[k.strip()] = v.strip()
    tolerance = parse_qty(args.tolerance)
    if tolerance is None or tolerance < 0:
        print(f"blocked: --tolerance {args.tolerance!r} is not a number of 0 or more")
        return 2
    if args.out and args.out.exists():
        print(f"blocked: {args.out} exists; give a new file name for --out (nothing is overwritten)")
        return 2

    paths = {}
    if args.folder:
        if not args.folder.is_dir():
            print(f"blocked: {args.folder} does not exist or is not a folder")
            return 2
        paths = find_files(args.folder)
    for kind, given in (("receipts", args.receipts), ("production", args.production),
                        ("shipments", args.shipments), ("on_hand", args.on_hand)):
        if given:
            if not given.is_file():
                print(f"blocked: {given} does not exist")
                return 2
            paths[kind] = given
    if not paths:
        print("blocked: no records found; give a folder with receipts*.csv, production*.csv and shipments*.csv,"
              " or name them with --receipts, --production, --shipments")
        return 2
    if "receipts" not in paths:
        print("blocked: no receipts file found, so no lot can be traced back to a supplier; name it with --receipts")
        return 2

    data = {}
    for kind in KINDS:
        if kind in paths:
            rows, err = read_rows(paths[kind], kind, required[kind], aliases, mapping)
            if err:
                print(f"blocked: {err}")
                return 2
            data[kind] = rows
        else:
            data[kind] = []
    if not any(data[k] for k in ("receipts", "production", "shipments")):
        print("blocked: the record files have no rows")
        return 2

    print("Read: " + ", ".join(f"{k} {paths[k].name} ({len(data[k])} rows)" for k in KINDS if k in paths))
    for kind in ("production", "shipments"):
        if kind not in paths:
            print(f"WARN no {kind} file: {'no lot is made from another' if kind == 'production' else 'no lot reaches a customer'}"
                  " in these records")

    fails, warns, unverified = [], [], []
    received, made_from, made_qty, used_in, shipped, on_hand = {}, {}, {}, {}, {}, set()
    in_date, out_events, blank_qty = {}, {}, {}

    def date_of(row, lot):
        text = row.get("date", "")
        if not text:
            return None
        try:
            return datetime.datetime.strptime(text, args.date_format).date()
        except ValueError:
            unverified.append((lot, f"{row['_where']}: unreadable date {text!r}"))
            return None

    def qty_of(row, key, lot):
        if key not in row:
            return None
        text = row.get(key, "")
        if not text:
            if key == "qty":
                blank_qty.setdefault(lot, []).append(row["_where"])
            return None
        q = parse_qty(text)
        if q is None:
            unverified.append((lot, f"{row['_where']}: unreadable quantity {text!r}"))
        return q

    for row in data["receipts"]:
        lot = row.get("lot", "")
        if not lot:
            fails.append((None, f"broken link: {row['_where']}: receipt with no lot number"))
            continue
        if not row.get("supplier") or not row.get("supplier_lot"):
            gap = "supplier" if not row.get("supplier") else "supplier lot"
            fails.append((lot, f"broken link: {lot} received with no {gap} ({row['_where']})"))
        received.setdefault(lot, []).append(row)
        d = date_of(row, lot)
        if d and (lot not in in_date or d < in_date[lot]):
            in_date[lot] = d
    for row in data["production"]:
        lot = row.get("lot", "")
        if not lot:
            fails.append((None, f"broken link: {row['_where']}: production row with no output lot"))
            continue
        inp = row.get("input_lot", "")
        made_from.setdefault(lot, [])
        if not inp:
            fails.append((lot, f"broken link: {lot} produced with no input lot recorded ({row['_where']})"))
        else:
            made_from[lot].append(inp)
            used_in.setdefault(inp, []).append((lot, row))
        oq = qty_of(row, "output_qty", lot)
        if oq is not None:
            made_qty[lot] = max(made_qty.get(lot, oq), oq)
        d = date_of(row, lot)
        if d and (lot not in in_date or d < in_date[lot]):
            in_date[lot] = d
        if inp:
            out_events.setdefault(inp, []).append((d, f"used in {lot}", qty_of(row, "qty", inp), row["_where"]))
    for row in data["shipments"]:
        lot = row.get("lot", "")
        if not lot:
            fails.append((None, f"broken link: {row['_where']}: shipment with no lot number"))
            continue
        if not row.get("customer"):
            fails.append((lot, f"broken link: {lot} shipped with no customer ({row['_where']})"))
        shipped.setdefault(lot, []).append(row)
        out_events.setdefault(lot, []).append((date_of(row, lot), f"shipped to {row.get('customer') or '?'}",
                                               qty_of(row, "qty", lot), row["_where"]))
    for row in data["on_hand"]:
        if row.get("lot"):
            on_hand.add(row["lot"])

    lots = set(received) | set(made_from) | set(used_in) | set(shipped) | on_hand

    # lots that no record brings into being
    for lot in sorted(lots):
        if lot in received or lot in made_from:
            continue
        refs = [f"used in {o} ({r['_where']})" for o, r in used_in.get(lot, [])]
        refs += [f"shipped ({r['_where']})" for r in shipped.get(lot, [])]
        refs += ["listed on hand"] if lot in on_hand else []
        fails.append((lot, f"broken link: {lot} has no receipt and no production record but is " + "; ".join(refs)))

    # backward trace to supplier lots, with cycle detection
    origin_memo, cycles = {}, set()

    def back(lot, stack):
        """Return (set of (supplier, supplier_lot), list of dead-end lots)."""
        if lot in stack:
            cycles.add(" -> ".join(stack[stack.index(lot):] + [lot]))
            return set(), []
        if lot in origin_memo:
            return origin_memo[lot]
        sources, dead = set(), []
        for r in received.get(lot, []):
            if r.get("supplier") and r.get("supplier_lot"):
                sources.add((r["supplier"], r["supplier_lot"]))
            else:
                dead.append(lot)
        if lot in made_from:
            if not made_from[lot]:
                dead.append(lot)
            for inp in made_from[lot]:
                s, d = back(inp, stack + [lot])
                sources |= s
                dead += d
        if lot not in received and lot not in made_from:
            dead.append(lot)
        origin_memo[lot] = (sources, sorted(set(dead)))
        return origin_memo[lot]

    def forward(lot, stack):
        """Return (set of (customer, lot shipped), list of lots with no destination)."""
        if lot in stack:
            return set(), []
        dests, dead = set(), []
        for r in shipped.get(lot, []):
            if r.get("customer"):
                dests.add((r["customer"], lot))
        for out, _ in used_in.get(lot, []):
            d, e = forward(out, stack + [lot])
            dests |= d
            dead += e
        if lot not in shipped and lot not in used_in:
            dead.append(lot)
        return dests, sorted(set(dead))

    chains = {}
    for lot in sorted(lots):
        s, d = back(lot, [])
        f, e = forward(lot, [])
        chains[lot] = {"suppliers": sorted(f"{a} lot {b}" for a, b in s), "origin_gaps": d,
                       "customers": sorted(f"{a} (lot {b})" for a, b in f), "open_ends": e}

    scope = lots
    if args.lot:
        if args.lot not in lots:
            print(f"blocked: lot {args.lot!r} is not in any record; check the spelling (lots seen: "
                  f"{', '.join(sorted(lots)[:8])}{' ...' if len(lots) > 8 else ''})")
            return 2

        def closure(start, step):
            seen, todo = set(), [start]
            while todo:
                x = todo.pop()
                if x in seen:
                    continue
                seen.add(x)
                todo += step(x)
            return seen
        scope = closure(args.lot, lambda x: made_from.get(x, [])) | closure(args.lot, lambda x: [o for o, _ in used_in.get(x, [])])
        c = chains[args.lot]
        print(f"Trace of {args.lot}:")
        print("  back to   " + ("; ".join(c["suppliers"]) or "(no supplier lot)"))
        print("  on to     " + ("; ".join(c["customers"]) or "(no customer)"))
        print(f"  lots in chain: {', '.join(sorted(scope))}")

    for cyc in sorted(cycles):
        if set(cyc.split(" -> ")) & scope:
            fails.append((cyc.split(" -> ")[0], f"cycle: {cyc}"))
    for lot in sorted(scope):
        gaps = [g for g in chains[lot]["origin_gaps"] if g != lot]
        if lot in received or lot in made_from:
            if gaps:
                fails.append((lot, f"no origin: {lot} traces back to {', '.join(gaps)}, where the trail stops before a supplier lot"))
            elif not chains[lot]["suppliers"] and not any(f[0] == lot for f in fails):
                fails.append((lot, f"no origin: {lot} does not trace back to any supplier lot"))
        if lot not in shipped and lot not in used_in:
            if lot in on_hand:
                continue
            if "on_hand" in paths:
                fails.append((lot, f"no destination: {lot} was not shipped, not used in production and is not on hand"))
            else:
                warns.append(f"no destination: {lot} was not shipped or used in production (still in stock? give an on-hand file)")
        if len(received.get(lot, [])) and lot in made_from:
            warns.append(f"two origins: {lot} is both received and produced")
        sups = {r.get("supplier") for r in received.get(lot, []) if r.get("supplier")}
        if len(sups) > 1:
            warns.append(f"two origins: {lot} received from {len(sups)} suppliers ({', '.join(sorted(sups))})")

    # dates and quantities
    has_qty = any("qty" in r for k in ("receipts", "production", "shipments") for r in data[k][:1])
    if not has_qty:
        warns.append("quantities not checked: no qty column in the records")
    else:
        for k in ("receipts", "production", "shipments"):
            if data[k] and "qty" not in data[k][0]:
                warns.append(f"quantities not checked for lots that move through {paths[k].name}: it has no qty column")
    for lot in sorted(scope):
        start = in_date.get(lot)
        for d, what, q, where in out_events.get(lot, []):
            if start and d and d < start:
                fails.append((lot, f"out before in: {lot} {what} on {d}, before it was received or made on {start} ({where})"))
        if not has_qty:
            continue
        if lot in received:
            qin = [qty_of(r, "qty", lot) for r in received[lot]]
        elif lot in made_qty:
            qin = [made_qty[lot]]
        else:
            continue
        qout = [q for _, _, q, _ in out_events.get(lot, [])]
        if not qout:
            continue
        if any(q is None for q in qin + qout):
            if lot in blank_qty and not any(u[0] == lot for u in unverified):
                unverified.append((lot, f"{lot}: quantity blank ({', '.join(dict.fromkeys(blank_qty[lot]))}), so what went out"
                                        " cannot be checked against what came in"))
                continue
            if lot in made_from and lot not in made_qty and lot not in received:
                unverified.append((lot, f"{lot}: output_qty missing, so its use cannot be checked against what was made"))
            continue
        total_in, total_out = sum(qin, Decimal(0)), sum(qout, Decimal(0))
        if total_out - total_in > tolerance:
            fails.append((lot, f"over-use: {lot} out {total_out} (shipped and used) but only {total_in} came in"))
    for lot in sorted(scope):
        if lot in made_from and lot not in received and lot not in made_qty and has_qty and out_events.get(lot):
            if not any(u[0] == lot for u in unverified):
                unverified.append((lot, f"{lot}: no output_qty, so its use cannot be checked against what was made"))

    fails = [f for f in fails if f[0] is None or f[0] in scope or args.lot is None]
    unverified = [u for u in unverified if u[0] in scope]
    seen = set()
    fails = [f for f in fails if not (f[1] in seen or seen.add(f[1]))]
    useen = set()
    unverified = [u for u in unverified if not (u[1] in useen or useen.add(u[1]))]

    n_sup = sum(1 for lot in scope if chains[lot]["suppliers"] and not [g for g in chains[lot]["origin_gaps"]])
    n_cus = sum(1 for lot in scope if chains[lot]["customers"])
    print(f"Checked {len(scope)} lots: {n_sup} trace back to supplier lots on every branch, {n_cus} reach a customer")
    for _, msg in fails:
        print(f"FAIL {msg}")
    for msg in dict.fromkeys(warns):
        print(f"WARN {msg}")
    for _, msg in unverified:
        print(f"NOT VERIFIED {msg}")
    print("Checked the links between these records only; not against a regulation's traceability rules.")

    if args.out:
        try:
            with open(args.out, "x", encoding="utf-8") as fh:
                json.dump({k: chains[k] for k in sorted(scope)}, fh, indent=2)
            print(f"Wrote {args.out}")
        except OSError as exc:
            print(f"blocked: cannot write {args.out}: {exc}")
            return 2

    if fails:
        extra = f", {len(unverified)} not verified" if unverified else ""
        print(f"RESULT fail: {len(fails)} problem(s){extra}")
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked")
        return 2
    print(f"RESULT pass: {len(scope)} lots trace back to supplier lots and forward with no broken links")
    return 0


if __name__ == "__main__":
    sys.exit(main())
