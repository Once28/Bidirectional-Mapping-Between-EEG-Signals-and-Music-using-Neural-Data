#!/usr/bin/env python3
"""Check a shelf plan (planogram) against its fixture and the listing. Read-only.

  planogram_check.py --fixture shelves.csv --placements plan.csv --listing listing.csv
  planogram_check.py --fixture shelves.csv --placements plan.csv --listing listing.csv --products sizes.csv
  planogram_check.py ... --gap 0.5 --tolerance 0 --min-facings 2 --unit cm
  planogram_check.py ... --map width="Facing W" --map sku="Item"

Files (CSV, headers found by common names; --map canonical=header names one the script missed):
  --fixture     one row per shelf: fixture (optional, default "1"), shelf, width, clearance
                (if only one file has a fixture column and it names one fixture, shelves match by number)
                (clearance = the usable height above the shelf, up to the shelf above)
  --placements  one row per product block on a shelf: fixture (optional), shelf, sku, facings,
                width and height of ONE unit (or taken from --products), stack (optional, units high, default 1)
  --listing     the SKUs that belong on this plan: sku, min_facings (optional)
  --products    optional sizes by SKU: sku, width, height (used when a placement has none)

What it checks:
  width       per shelf: sum(facings x unit width) + gaps between facings <= shelf width + --tolerance
  height      per placement: unit height x stack <= the shelf's clearance + --tolerance
  shelves     every placement sits on a shelf the fixture file lists; no shelf listed twice
  listed      every SKU on the listing is placed with at least one facing
  unlisted    no SKU is placed that the listing does not hold
  facings     total facings per SKU (across all shelves) >= its min_facings, or --min-facings,
              or the default in references/thresholds.json
All sizes are compared in one unit (--unit is only the label printed). Decimal arithmetic, no rounding.
Shelf fill (used width / shelf width) is printed for information; empty space does not fail the check.

Without --listing the listed, unlisted and facings checks cannot run and the result is not verified.

Exit codes: 0 = pass, 1 = fail (a shelf over width, a product too tall, a listed SKU missing,
            an unlisted SKU placed, too few facings, a placement on an unknown or doubled shelf),
            2 = not verified (a size or facing count missing or unreadable, no listing given)
                or blocked (a file missing or empty, columns it cannot map, several fixtures
                in one file but no fixture column in the other).
The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
THRESHOLDS = HERE.parent / "references" / "thresholds.json"

ALIASES = {
    "fixture": ["fixture", "fixture_id", "bay", "module", "gondola", "section"],
    "shelf": ["shelf", "shelf_id", "shelf_no", "shelf_number", "level", "row"],
    "width": ["width", "unit_width", "facing_width", "product_width", "shelf_width", "w"],
    "clearance": ["clearance", "shelf_clearance", "height", "shelf_height", "max_height", "opening"],
    "sku": ["sku", "item", "item_code", "product", "product_code", "upc", "gtin", "ean", "article"],
    "facings": ["facings", "facing", "faces", "facings_wide", "horizontal_facings"],
    "height": ["height", "unit_height", "product_height", "h"],
    "stack": ["stack", "high", "facings_high", "vertical_facings", "units_high"],
    "min_facings": ["min_facings", "minimum_facings", "min_faces", "min"],
}
NEEDED = {
    "fixture": ["shelf", "width", "clearance"],
    "placements": ["shelf", "sku", "facings"],
    "listing": ["sku"],
    "products": ["sku"],
}
OPTIONAL = {
    "fixture": ["fixture"],
    "placements": ["fixture", "width", "height", "stack"],
    "listing": ["min_facings"],
    "products": ["width", "height"],
}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def num(text):
    """Parse a size or count; None if empty, ValueError if unreadable or negative."""
    if text is None or str(text).strip() == "":
        return None
    s = re.sub(r"[a-zA-Z\s]+$", "", str(text).strip())
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    if value < 0 or not value.is_finite():
        raise ValueError(text)
    return value


def read(path, kind, mapping):
    """Return (rows as canonical dicts with _row, missing canonical columns, headers)."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        raw = list(reader)
    normed = {norm(h): h for h in headers}
    cols = {}
    for canon in NEEDED[kind] + OPTIONAL[kind]:
        if canon in mapping and (mapping[canon] in headers or norm(mapping[canon]) in normed):
            cols[canon] = mapping[canon] if mapping[canon] in headers else normed[norm(mapping[canon])]
            continue
        for n in ALIASES[canon]:
            if n in normed and normed[n] not in cols.values():
                cols[canon] = normed[n]
                break
    missing = [c for c in NEEDED[kind] if c not in cols]
    rows = []
    for i, r in enumerate(raw, 2):
        if not any((v or "").strip() for v in r.values() if isinstance(v, str)):
            continue
        rows.append({c: (r.get(h) or "").strip() for c, h in cols.items()} | {"_row": i})
    return rows, missing, headers


def fmt(d):
    d = d.normalize()
    return f"{d:f}"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--fixture", required=False, help="CSV of shelves: fixture, shelf, width, clearance")
    p.add_argument("--placements", required=False, help="CSV of the plan: fixture, shelf, sku, facings, width, height, stack")
    p.add_argument("--listing", help="CSV of the SKUs that belong on the plan: sku, min_facings")
    p.add_argument("--products", help="CSV of unit sizes by SKU: sku, width, height")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--gap", help="space left between neighbouring facings (default from references/thresholds.json)")
    p.add_argument("--tolerance", help="overhang accepted on width and height (default from references/thresholds.json)")
    p.add_argument("--min-facings", type=int, help="minimum facings for SKUs the listing gives none for")
    p.add_argument("--unit", default="cm", help="label for sizes in the output (default cm); no conversion is done")
    args = p.parse_args()

    if not args.fixture or not args.placements:
        print("blocked: give both --fixture (shelf sizes) and --placements (the plan)")
        return 2
    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = (x.strip() for x in m.split("=", 1))
        if k not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(ALIASES)}")
            return 2
        mapping[k] = v

    try:
        th = json.loads(THRESHOLDS.read_text(encoding="utf-8"))
        gap = Decimal(args.gap) if args.gap is not None else Decimal(str(th["gap_between_facings"]["value"]))
        tol = Decimal(args.tolerance) if args.tolerance is not None else Decimal(str(th["tolerance"]["value"]))
        default_min = args.min_facings if args.min_facings is not None else int(th["default_min_facings"]["value"])
    except (OSError, ValueError, KeyError, InvalidOperation) as exc:
        print(f"blocked: thresholds could not be read ({exc}); pass --gap, --tolerance and --min-facings")
        return 2
    if gap < 0 or tol < 0 or default_min < 0:
        print("blocked: --gap, --tolerance and --min-facings cannot be negative")
        return 2
    u = args.unit

    files = {"fixture": args.fixture, "placements": args.placements, "listing": args.listing, "products": args.products}
    data = {}
    for kind, path in files.items():
        if path is None:
            continue
        path = pathlib.Path(path)
        if not path.is_file():
            print(f"blocked: {kind} file {path} does not exist")
            return 2
        try:
            rows, missing, headers = read(path, kind, mapping)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: {kind} file {path} could not be read ({exc})")
            return 2
        if missing:
            print(f"columns seen in {path.name}: {', '.join(headers) or '(none)'}")
            print(f"blocked: {kind} file has no column for {', '.join(missing)}; name it with --map {missing[0]}=<header>")
            return 2
        if not rows and kind in ("fixture", "placements", "listing"):
            print(f"blocked: {kind} file {path} has no rows")
            return 2
        data[kind] = rows
        print(f"read {kind}: {path.name}, {len(rows)} rows")
    print(f"settings: gap between facings {fmt(gap)} {u}, tolerance {fmt(tol)} {u}, default min facings {default_min}")
    print(f"thresholds file: {THRESHOLDS.name} (mstack defaults, verified false; use your retailer's planogram standard)")

    fails, unver, info = [], [], []

    # one file has a fixture (bay) column and the other does not: match by shelf when there is one fixture
    fx_has = "fixture" in data["fixture"][0]
    pl_has = "fixture" in data["placements"][0]
    if fx_has != pl_has:
        with_col, without = ("fixture", "placements") if fx_has else ("placements", "fixture")
        ids = sorted({r.get("fixture") or "1" for r in data[with_col]})
        if len(ids) != 1:
            print(f"blocked: the {with_col} file names {len(ids)} fixtures ({', '.join(ids[:5])}) but the {without} "
                  f"file has no fixture column; add one or name it with --map fixture=<header>")
            return 2
        for r in data[without]:
            r["fixture"] = ids[0]
        print(f"note: the {without} file has no fixture column; its shelves are matched to fixture {ids[0]}")

    # shelves
    shelves = {}
    for r in data["fixture"]:
        key = (r.get("fixture") or "1", r["shelf"])
        label = f"fixture {key[0]} shelf {key[1]}"
        if key in shelves:
            fails.append(f"{label}: listed twice in the fixture file (rows {shelves[key]['_row']} and {r['_row']})")
            continue
        try:
            w, c = num(r["width"]), num(r["clearance"])
        except ValueError as exc:
            unver.append(f"{label}: unreadable size {exc} (fixture row {r['_row']})")
            w = c = None
        shelves[key] = {"width": w, "clearance": c, "_row": r["_row"], "used": Decimal(0), "facings": 0,
                        "width_known": w is not None, "label": label}

    # sizes by SKU from --products
    sizes = {}
    for r in data.get("products", []):
        try:
            sizes[r["sku"]] = (num(r.get("width")), num(r.get("height")))
        except ValueError as exc:
            unver.append(f"products row {r['_row']} SKU {r['sku']}: unreadable size {exc}")

    placed, unknown_facings = {}, set()
    for r in data["placements"]:
        sku, row = r["sku"], r["_row"]
        key = (r.get("fixture") or "1", r["shelf"])
        where = f"plan row {row} SKU {sku}"
        if not sku:
            fails.append(f"plan row {row}: no SKU")
            continue
        try:
            facings = num(r["facings"])
        except ValueError as exc:
            unver.append(f"{where}: unreadable facings {exc}")
            unknown_facings.add(sku)
            continue
        if facings is None:
            unver.append(f"{where}: no facing count")
            unknown_facings.add(sku)
            continue
        if facings != facings.to_integral_value():
            fails.append(f"{where}: facings {fmt(facings)} is not a whole number")
            continue
        facings = int(facings)
        try:
            stack = num(r.get("stack")) or Decimal(1)
            w, h = num(r.get("width")), num(r.get("height"))
        except ValueError as exc:
            unver.append(f"{where}: unreadable size {exc}")
            w = h = None
            stack = Decimal(1)
        pw, ph = sizes.get(sku, (None, None))
        w = w if w is not None else pw
        h = h if h is not None else ph
        if facings > 0:
            placed.setdefault(sku, []).append((key, facings))
        if key not in shelves:
            fails.append(f"{where}: shelf {key[1]} of fixture {key[0]} is not in the fixture file")
            continue
        s = shelves[key]
        if facings == 0:
            continue
        s["facings"] += facings
        if w is None:
            unver.append(f"{where}: no unit width, so {s['label']} width cannot be checked")
            s["width_known"] = False
        else:
            s["used"] += w * facings
        if h is None:
            unver.append(f"{where}: no unit height, so its fit under the clearance is not checked")
        elif s["clearance"] is not None:
            need = h * stack
            if need > s["clearance"] + tol:
                stack_txt = f" ({fmt(h)} x {fmt(stack)} high)" if stack != 1 else ""
                fails.append(f"{where}: height {fmt(need)} {u}{stack_txt} exceeds {s['label']} clearance "
                             f"{fmt(s['clearance'])} {u} by {fmt(need - s['clearance'])} {u}")

    checked_width = 0
    for key, s in shelves.items():
        if s["width"] is None:
            continue
        gaps = gap * max(s["facings"] - 1, 0)
        used = s["used"] + gaps
        if not s["width_known"]:
            continue
        checked_width += 1
        fill = (used / s["width"] * 100).quantize(Decimal("0.1")) if s["width"] else Decimal(0)
        gap_txt = f" incl. {fmt(gaps)} {u} of gaps" if gaps else ""
        if used > s["width"] + tol:
            fails.append(f"{s['label']}: facings take {fmt(used)} {u}{gap_txt} on a {fmt(s['width'])} {u} shelf, "
                         f"over by {fmt(used - s['width'])} {u}")
        else:
            info.append(f"{s['label']}: {fmt(used)} of {fmt(s['width'])} {u} used ({fill}% fill), {s['facings']} facings")

    listing_checked = False
    if "listing" in data:
        listing_checked = True
        listed = {}
        for r in data["listing"]:
            sku = r["sku"]
            if not sku:
                continue
            mf = default_min
            if r.get("min_facings"):
                try:
                    v = num(r["min_facings"])
                    mf = int(v) if v is not None else default_min
                except ValueError as exc:
                    unver.append(f"listing row {r['_row']} SKU {sku}: unreadable min_facings {exc}")
                    mf = None
            listed[sku] = mf
        for sku, mf in listed.items():
            total = sum(f for _, f in placed.get(sku, []))
            if sku in unknown_facings:
                unver.append(f"SKU {sku}: a facing count is unreadable, so listing and minimum facings are not checked")
            elif total == 0:
                fails.append(f"SKU {sku}: on the listing but not placed")
            elif mf is not None and total < mf:
                fails.append(f"SKU {sku}: {total} facing(s) placed, the minimum is {mf}")
        for sku in sorted(set(placed) | unknown_facings):
            if sku not in listed:
                fails.append(f"SKU {sku}: placed but not on the listing")
    else:
        unver.append("no --listing given: listed, unlisted and minimum-facings checks did not run")

    print(f"checked: {len(shelves)} shelves, {len(data['placements'])} placements, {len(placed)} SKUs placed, "
          f"{checked_width} shelf widths, listing {'yes' if listing_checked else 'no'}")
    for line in info:
        print("INFO " + line)
    for line in fails:
        print("FAIL " + line)
    for line in unver:
        print("NOT VERIFIED " + line)
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s); first: {fails[0]}")
        return 1
    if unver:
        print(f"RESULT not verified: {len(unver)} item(s) could not be checked; first: {unver[0]}")
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
