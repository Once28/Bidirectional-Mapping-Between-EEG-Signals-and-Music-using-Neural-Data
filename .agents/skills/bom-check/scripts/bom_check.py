#!/usr/bin/env python3
"""Check a bill of materials against an item master, then flatten it. Read-only.

  bom_check.py bom.csv --items items.csv
  bom_check.py bom.csv --items items.csv --top FG-100 --build 25
  bom_check.py bom.csv --items items.csv --map parent="Assembly" --map qty="Qty Per"
  bom_check.py bom.csv --items items.csv --out flat.csv           new file; refuses to overwrite

The BOM is a CSV with one row per parent-component line (a single-level BOM, all levels in one file).
The item master is a CSV with one row per item and its stock unit of measure.

What it checks:
  loops       no item is its own parent, directly or through other assemblies (each loop is printed as a path)
  missing     every component and every parent is in the item master
  quantity    every quantity per parent is a number above zero
  units       the unit on a BOM line is the item master's unit for that component (spellings merged with
              references/uom-aliases.json or --uom-aliases; no conversion factor is ever applied)
  duplicates  the same parent-component pair on two lines (a warning; the quantities are added up)
Then, if the tops have no loop, it explodes each top item (an item that is never a component, or --top)
through every level and prints the total quantity of each component for --build units of the top.

Columns are found by common names; --map canonical=header (repeatable) names a column it missed.
BOM canonical names: parent component qty uom.  Item master canonical names: item uom.

Exit codes: 0 = pass, 1 = fail (a loop, a missing item, a quantity of zero or below, a unit mismatch),
            2 = not verified (a quantity it cannot read, a unit missing on the BOM line or in the item master)
                or blocked (a file that does not exist, no rows, columns it cannot map, an output file that exists).
The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
UOM_FILE = HERE.parent / "references" / "uom-aliases.json"

BOM_ALIASES = {
    "parent": ["parent", "parent_item", "parent_part", "assembly", "parent_number", "parent_sku", "fg", "parent_id"],
    "component": ["component", "child", "component_item", "child_item", "child_part", "component_part", "part",
                  "component_number", "component_sku", "child_id", "component_id"],
    "qty": ["qty", "quantity", "qty_per", "quantity_per", "qty_per_parent", "usage", "per"],
    "uom": ["uom", "unit", "units", "unit_of_measure", "bom_uom", "uom_code"],
}
ITEM_ALIASES = {
    "item": ["item", "item_number", "item_no", "item_id", "item_code", "part", "part_number", "part_no", "sku", "code",
             "material", "number"],
    "uom": ["uom", "unit", "units", "unit_of_measure", "base_uom", "stock_uom", "uom_code"],
}


def norm(h):
    return "".join(c if c.isalnum() else "_" for c in (h or "").strip().lower()).strip("_")


def blocked(msg):
    print(f"blocked: {msg}")
    return 2


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        rows = [r for r in reader if any((v or "").strip() for v in r.values() if isinstance(v, str))]
        return reader.fieldnames or [], rows


def find_columns(headers, aliases, maps, required, label):
    """Return ({canonical: header}, error message or None)."""
    by_norm = {norm(h): h for h in headers}
    cols = {}
    for canon, names in aliases.items():
        if canon in maps:
            if maps[canon] not in headers:
                return None, f"--map {canon}={maps[canon]!r}: no such column in the {label}; columns seen: {', '.join(headers)}"
            cols[canon] = maps[canon]
            continue
        for n in names:
            if n in by_norm:
                cols[canon] = by_norm[n]
                break
    lacking = [c for c in required if c not in cols]
    if lacking:
        hint = " ".join(f'--map {c}="<header>"' for c in lacking)
        return None, f"no {', '.join(lacking)} column in the {label}; columns seen: {', '.join(headers)}; name it with {hint}"
    return cols, None


def load_aliases(path):
    data = json.loads(pathlib.Path(path).read_text())
    table = data.get("aliases", data)
    out = {}
    for canon, entry in table.items():
        spellings = entry.get("value", []) if isinstance(entry, dict) else entry
        for s in [canon] + list(spellings):
            out[s.strip().upper()] = canon.strip().upper()
    return out, bool(data.get("verified", False))


def find_loops(children):
    """Each loop once, as a list of items that starts and ends with the same item."""
    loops, seen_keys = [], set()
    state = {}

    def visit(node, path):
        state[node] = 1
        path.append(node)
        for c in sorted(children.get(node, ())):
            if state.get(c) == 1:
                loop = path[path.index(c):] + [c]
                body = loop[:-1]
                i = body.index(min(body))
                key = tuple(body[i:] + body[:i])
                if key not in seen_keys:
                    seen_keys.add(key)
                    loops.append(list(key) + [key[0]])
            elif state.get(c) is None:
                visit(c, path)
        path.pop()
        state[node] = 2

    sys.setrecursionlimit(max(10000, sys.getrecursionlimit()))
    for n in sorted(children):
        if state.get(n) is None:
            visit(n, [])
    return loops


def fmt(d):
    s = format(d.normalize(), "f")
    return s


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bom", help="BOM CSV, one row per parent-component line")
    ap.add_argument("--items", required=True, help="item master CSV, one row per item with its unit of measure")
    ap.add_argument("--top", action="append", default=[], help="top item to flatten (repeatable); default: every "
                    "parent that is never a component")
    ap.add_argument("--build", default="1", help="units of each top item to flatten for (default 1)")
    ap.add_argument("--map", action="append", default=[], help="canonical=header for the BOM (parent component qty uom)")
    ap.add_argument("--item-map", action="append", default=[], help="canonical=header for the item master (item uom)")
    ap.add_argument("--uom-aliases", default=str(UOM_FILE), help="JSON of unit spellings treated as the same unit")
    ap.add_argument("--out", help="write the flattened totals to this NEW CSV file (refuses to overwrite)")
    args = ap.parse_args()

    bom_path, item_path = pathlib.Path(args.bom), pathlib.Path(args.items)
    for p in (bom_path, item_path):
        if not p.exists():
            return blocked(f"{p} does not exist")
        if not p.is_file():
            return blocked(f"{p} is not a file")
    if args.out and pathlib.Path(args.out).exists():
        return blocked(f"{args.out} exists; give a new file name for --out")
    try:
        build = Decimal(args.build)
        if build <= 0:
            raise InvalidOperation
    except InvalidOperation:
        return blocked(f"--build {args.build!r} is not a number above zero")

    def parse_maps(items, allowed, flag):
        out = {}
        for m in items:
            if "=" not in m:
                return None, f"{flag} {m!r}: write it as canonical=header"
            k, v = m.split("=", 1)
            k = k.strip()
            if k not in allowed:
                return None, f"{flag} {k!r} is not a canonical name; use one of {', '.join(allowed)}"
            out[k] = v.strip()
        return out, None

    bmaps, err = parse_maps(args.map, BOM_ALIASES, "--map")
    if err:
        return blocked(err)
    imaps, err = parse_maps(args.item_map, ITEM_ALIASES, "--item-map")
    if err:
        return blocked(err)

    try:
        aliases, aliases_verified = load_aliases(args.uom_aliases)
    except (OSError, ValueError, AttributeError) as e:
        return blocked(f"cannot read the unit aliases file {args.uom_aliases}: {e}")

    try:
        bhead, brows = read_csv(bom_path)
        ihead, irows = read_csv(item_path)
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        return blocked(f"cannot read the CSV files: {e}")
    if not brows:
        return blocked(f"no BOM lines in {bom_path}")
    if not irows:
        return blocked(f"no items in {item_path}")
    bcols, err = find_columns(bhead, BOM_ALIASES, bmaps, ["parent", "component", "qty"], "BOM")
    if err:
        return blocked(err)
    icols, err = find_columns(ihead, ITEM_ALIASES, imaps, ["item"], "item master")
    if err:
        return blocked(err)

    def unit(u):
        u = (u or "").strip().upper()
        return aliases.get(u, u)

    print(f"BOM: {bom_path} ({len(brows)} lines); item master: {item_path} ({len(irows)} items)")
    print("columns used: BOM " + ", ".join(f"{k}={v!r}" for k, v in bcols.items())
          + "; items " + ", ".join(f"{k}={v!r}" for k, v in icols.items()))

    fails, unverified, warns = [], [], []
    master = {}
    for n, r in enumerate(irows, start=2):
        item = (r.get(icols["item"]) or "").strip()
        if not item:
            warns.append(f"item master row {n}: no item number; row skipped")
            continue
        u = unit(r.get(icols["uom"])) if "uom" in icols else ""
        if item in master:
            if master[item] != u:
                fails.append(f"item master: {item} is listed twice with different units ({master[item] or 'none'} and {u or 'none'})")
            else:
                warns.append(f"item master: {item} is listed twice")
        master.setdefault(item, u)
    if "uom" not in icols:
        unverified.append("item master has no unit column; units of measure not checked")

    children = defaultdict(dict)          # parent -> {component: Decimal qty}
    lines_of = defaultdict(list)          # (parent, component) -> row numbers
    qty_bad = set()
    for n, r in enumerate(brows, start=2):
        p = (r.get(bcols["parent"]) or "").strip()
        c = (r.get(bcols["component"]) or "").strip()
        tag = f"row {n} {p or '?'} -> {c or '?'}"
        if not p or not c:
            unverified.append(f"{tag}: parent or component is blank; line not checked")
            continue
        lines_of[(p, c)].append(n)
        raw = (r.get(bcols["qty"]) or "").strip()
        try:
            q = Decimal(raw.replace(",", ""))
            if not q.is_finite():
                raise InvalidOperation
        except InvalidOperation:
            unverified.append(f"{tag}: quantity {raw!r} is not a number")
            qty_bad.add((p, c))
            q = None
        if q is not None and q <= 0:
            fails.append(f"{tag}: quantity {raw} is not above zero")
            qty_bad.add((p, c))
        if q is not None:
            children[p][c] = children[p].get(c, Decimal(0)) + q
        else:
            children[p].setdefault(c, Decimal(0))
        if "uom" in icols and c in master:
            bu_raw = (r.get(bcols["uom"]) or "").strip() if "uom" in bcols else ""
            mu = master[c]
            if not mu:
                unverified.append(f"{tag}: {c} has no unit in the item master")
            elif not bu_raw:
                if "uom" in bcols:
                    unverified.append(f"{tag}: no unit on the BOM line (item master says {mu})")
            elif unit(bu_raw) != mu:
                fails.append(f"{tag}: unit {bu_raw} on the BOM line, item master says {mu}")
    if "uom" not in bcols and "uom" in icols:
        print("note: the BOM has no unit column; quantities are read in each component's item-master unit")

    for (p, c), rows in sorted(lines_of.items()):
        if len(rows) > 1:
            warns.append(f"{p} -> {c} is on {len(rows)} lines (rows {', '.join(map(str, rows))}); quantities added up")

    all_items = set(children) | {c for kids in children.values() for c in kids}
    for item in sorted(all_items):
        if item not in master:
            used_in = sorted(p for p, kids in children.items() if item in kids)
            where = f"used in {', '.join(used_in)}" if used_in else "a parent"
            fails.append(f"{item}: not in the item master ({where})")

    loops = find_loops(children)
    in_loop = {x for lp in loops for x in lp}
    for lp in loops:
        fails.append("loop: " + " -> ".join(lp))

    components = {c for kids in children.values() for c in kids}
    tops = list(args.top) or sorted(p for p in children if p not in components)
    for t in args.top:
        if t not in children:
            fails.append(f"--top {t}: has no BOM lines")

    def reach(item, seen=None):
        seen = seen if seen is not None else set()
        for c in children.get(item, {}):
            if c not in seen:
                seen.add(c)
                reach(c, seen)
        return seen

    flat_rows = []
    for t in tops:
        if t not in children:
            continue
        under = reach(t) | {t}
        if under & in_loop:
            unverified.append(f"{t}: not flattened, its structure contains a loop")
            continue
        if any((p, c) in qty_bad for p in under for c in children.get(p, {})):
            unverified.append(f"{t}: not flattened, a quantity under it is unreadable or not above zero")
            continue
        totals = defaultdict(Decimal)
        depth = defaultdict(int)

        def explode(item, mult, level):
            for c, q in children.get(item, {}).items():
                totals[c] += mult * q
                depth[c] = max(depth[c], level)
                explode(c, mult * q, level + 1)

        explode(t, build, 1)
        print(f"flattened {t} for {fmt(build)} unit(s): {len(totals)} components, {max(depth.values()) if depth else 0} level(s)")
        for c in sorted(totals):
            kind = "sub-assembly" if c in children else "bought/leaf"
            u = master.get(c, "") or "?"
            print(f"  {t}  {c}  {fmt(totals[c])} {u}  ({kind})")
            flat_rows.append({"top": t, "build": fmt(build), "component": c, "total_qty": fmt(totals[c]),
                              "uom": master.get(c, ""), "kind": kind})
    if not tops:
        unverified.append("no top item found: every parent is also a component (see loops)")

    if args.out and flat_rows:
        try:
            with open(args.out, "x", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=["top", "build", "component", "total_qty", "uom", "kind"])
                w.writeheader()
                w.writerows(flat_rows)
            print(f"flattened totals written to {args.out} (new file)")
        except FileExistsError:
            return blocked(f"{args.out} exists; give a new file name for --out")

    print(f"checked: {sum(len(v) for v in lines_of.values())} lines, {len(children)} parents, "
          f"{len(all_items)} items in the BOM, {len(tops)} top item(s)")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    if not aliases_verified:
        print("note: unit spellings come from an unverified example alias file; check it matches your company's units")
    if not loops:
        print("ok   no loops")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked")
        return 2
    print(f"RESULT pass: no loops, every item in the item master, quantities above zero, units match; "
          f"{len(tops)} top item(s) flattened")
    return 0


if __name__ == "__main__":
    sys.exit(main())
