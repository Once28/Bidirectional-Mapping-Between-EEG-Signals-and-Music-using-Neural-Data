#!/usr/bin/env python3
"""Check a product feed (CSV or JSON list) against GS1-style data rules. Read-only.

  product_data_check.py products.csv
  product_data_check.py products.json --units my-units.json --categories my-categories.json
  product_data_check.py products.csv --map gtin="EAN" --map net_content_uom="Unit"

What it checks, per row:
  gtin        present, digits only, length 8, 12, 13 or 14, and the GS1 mod-10 check digit is right
  duplicates  the same GTIN on more than one row, compared as GTIN-14 (so 012345678905 and 0012345678905
              are the same item)
  units       net_content_uom (and unit_content_uom) is a code in the units list
  pack size   pack_count x unit_content = net_content, after converting units of the same kind
              (mass with mass, volume with volume); checked only where all three are given
  attributes  the attributes the category requires (references/category-attributes.json, or --categories)
              are present and not empty

Lists shipped in references/ are small example lists, not the official GS1 code lists. Replace them with the
lists your retailer or data pool uses (--units, --categories). Not legal or regulatory advice.

Units file (JSON): {"units": {"value": {"g": {"dimension": "mass", "to_base": "1"}}}} or {"g": {...}}.
Categories file (JSON): {"categories": {"value": {"snack": ["brand", "allergens"]}}} or {"snack": [...]}.
Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: gtin name category net_content net_content_uom pack_count unit_content unit_content_uom.

Exit codes: 0 = pass, 1 = fail (bad or missing GTIN, wrong check digit, duplicate, unknown unit, pack size
            that does not add up, missing required attribute),
            2 = not verified (a row with no category or a category with no rule, an unreadable number, units
                of different kinds) or blocked (no file, no rows, no GTIN column, unreadable list file).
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
REFS = HERE.parent / "references"

ALIASES = {
    "gtin": ["gtin", "gtin14", "gtin_14", "gtin13", "ean", "ean13", "upc", "barcode", "item_gtin"],
    "name": ["name", "product_name", "description", "item_name", "title"],
    "category": ["category", "product_category", "gpc_category", "category_code"],
    "net_content": ["net_content", "net_contents", "net_qty", "net_quantity", "size", "content"],
    "net_content_uom": ["net_content_uom", "uom", "unit", "net_uom", "size_uom", "unit_of_measure"],
    "pack_count": ["pack_count", "units_per_pack", "pack_qty", "multipack", "count_per_pack", "inner_count"],
    "unit_content": ["unit_content", "content_per_unit", "unit_size", "each_content"],
    "unit_content_uom": ["unit_content_uom", "unit_uom", "each_uom"],
}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def map_headers(headers, mapping):
    found, normed = {}, {norm(h): h for h in headers}
    for canon, actual in mapping.items():
        if actual in headers:
            found[canon] = actual
        elif norm(actual) in normed:
            found[canon] = normed[norm(actual)]
    for canon, names in ALIASES.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    return found


def unwrap(data, key):
    """Accept {key: {"value": {...}}}, {key: {...}} or the bare table."""
    if isinstance(data, dict) and key in data:
        data = data[key]
    if isinstance(data, dict) and "value" in data and isinstance(data["value"], dict):
        data = data["value"]
    return data


def gtin_check_digit(body):
    """GS1 mod-10: weights 3 and 1 alternate from the rightmost digit of the body."""
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10


def check_gtin(raw):
    """Return (gtin14 or None, problem or None)."""
    s = (raw or "").strip().replace(" ", "").replace("-", "")
    if not s:
        return None, "no GTIN"
    if re.fullmatch(r"\d+(\.\d+)?[eE]\+?\d+", s):
        return None, f"GTIN {raw!r} is in scientific notation; a spreadsheet turned it into a number and the digits are lost"
    if not s.isdigit():
        return None, f"GTIN {raw!r} has characters other than digits"
    if len(s) not in (8, 12, 13, 14):
        hint = "; leading zeros may have been dropped" if len(s) < 14 else ""
        return None, f"GTIN {s} has {len(s)} digits, expected 8, 12, 13 or 14{hint}"
    want = gtin_check_digit(s[:-1])
    if int(s[-1]) != want:
        return None, f"GTIN {s}: check digit is {s[-1]}, expected {want}"
    return s.zfill(14), None


def number(text):
    if text is None or str(text).strip() == "":
        return None
    try:
        return Decimal(str(text).strip().replace(",", ""))
    except InvalidOperation:
        raise ValueError(text)


def read_rows(path):
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("products") or data.get("items") or []
        if not isinstance(data, list):
            data = []
        rows = [r for r in data if isinstance(r, dict)]
        headers = []
        for r in rows:
            for k in r:
                if k not in headers:
                    headers.append(k)
        rows = [{k: ("" if v is None else str(v)) for k, v in r.items()} for r in rows]
        return rows, headers, 1
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        return list(reader), reader.fieldnames or [], 2


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="a CSV of products, one row per item, or a .json list of products")
    p.add_argument("--units", help="JSON units list (default: references/units.json, an example list)")
    p.add_argument("--categories", help="JSON required attributes per category (default: references/category-attributes.json)")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--tolerance", default="0", help="largest pack-size difference accepted, in the net content unit (default 0)")
    args = p.parse_args()

    src = pathlib.Path(args.source)
    if not src.is_file():
        print(f"blocked: {src} does not exist or is not a file")
        return 2
    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = m.split("=", 1)
        if k.strip() not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(ALIASES)}")
            return 2
        mapping[k.strip()] = v.strip()
    try:
        tol = Decimal(args.tolerance)
    except InvalidOperation:
        print(f"blocked: --tolerance {args.tolerance!r} is not a number")
        return 2

    units_path = pathlib.Path(args.units) if args.units else REFS / "units.json"
    cats_path = pathlib.Path(args.categories) if args.categories else REFS / "category-attributes.json"
    try:
        units_raw = json.loads(units_path.read_text(encoding="utf-8"))
        units = {str(k).strip().lower(): v for k, v in unwrap(units_raw, "units").items()}
        for code, u in units.items():
            u["to_base"] = Decimal(str(u.get("to_base", "1")))
    except (OSError, ValueError, AttributeError, InvalidOperation, TypeError) as exc:
        print(f"blocked: cannot read the units list {units_path}: {exc}")
        return 2
    try:
        cats_raw = json.loads(cats_path.read_text(encoding="utf-8"))
        cats = {str(k).strip().lower(): list(v) for k, v in unwrap(cats_raw, "categories").items()}
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        print(f"blocked: cannot read the categories file {cats_path}: {exc}")
        return 2

    try:
        rows, headers, first = read_rows(src)
    except (OSError, UnicodeDecodeError, csv.Error, ValueError) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    if not rows:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no product rows in {src}")
        return 2
    cols = map_headers(headers, mapping)
    if "gtin" not in cols:
        print(f"columns seen: {', '.join(headers)}")
        print("blocked: no GTIN column found; name it with --map gtin=<header>")
        return 2

    print(f"product data check: {len(rows)} rows from {src}")
    print(f"units list: {units_path} ({len(units)} codes); categories: {cats_path} ({len(cats)} categories)")
    for label, raw in (("units", units_raw), ("categories", cats_raw)):
        node = raw.get(label) if isinstance(raw, dict) else None
        if isinstance(node, dict) and node.get("verified") is False:
            print(f"note: the {label} file is marked unverified (an example list); replace it with your retailer's list")

    fails, unverified, warns = [], [], []
    seen = {}
    counts = {"gtin": 0, "unit": 0, "pack": 0, "attrs": 0}
    for i, row in enumerate(rows, first):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else ""
        raw_gtin = get("gtin")
        tag = f"row {i} ({raw_gtin or 'no GTIN'})"
        g14, problem = check_gtin(raw_gtin)
        if problem:
            fails.append(f"{tag}: {problem}")
        else:
            counts["gtin"] += 1
            seen.setdefault(g14, []).append((i, raw_gtin))

        # units
        known = {}
        for field in ("net_content_uom", "unit_content_uom"):
            code = get(field)
            if not code:
                continue
            if code.lower() in units:
                known[field] = units[code.lower()]
                counts["unit"] += 1
            else:
                fails.append(f"{tag}: {field} {code!r} is not in the units list")

        # pack size
        try:
            net, count, each = number(get("net_content")), number(get("pack_count")), number(get("unit_content"))
        except ValueError as exc:
            unverified.append(f"{tag}: unreadable number {exc}; pack size not checked")
            net = count = each = None
        if net is not None and count is not None and each is not None:
            nu = known.get("net_content_uom")
            eu = known.get("unit_content_uom", nu if not get("unit_content_uom") else None)
            if not get("net_content_uom"):
                unverified.append(f"{tag}: net content has no unit; pack size not checked")
            elif nu is None or eu is None:
                pass  # unknown unit already failed
            elif nu.get("dimension") != eu.get("dimension"):
                unverified.append(f"{tag}: unit content is {eu.get('dimension')} but net content is "
                                  f"{nu.get('dimension')}; pack size not checked")
            else:
                expected = count * each * eu["to_base"] / nu["to_base"]
                diff = abs(expected - net)
                if diff > tol:
                    fails.append(f"{tag}: pack size {count} x {each} {get('unit_content_uom') or get('net_content_uom')}"
                                 f" = {expected.normalize():f} {get('net_content_uom')}, but net content says "
                                 f"{net.normalize():f}")
                else:
                    counts["pack"] += 1
        elif count is not None or each is not None:
            warns.append(f"{tag}: pack count or unit content given without the rest; pack size not checked")

        # required attributes
        cat = get("category")
        if not cat:
            unverified.append(f"{tag}: no category; required attributes not checked")
        elif cat.lower() not in cats:
            unverified.append(f"{tag}: category {cat!r} has no rule in the categories file; attributes not checked")
        else:
            missing = []
            for attr in cats[cat.lower()]:
                c = attr if attr in row else (cols.get(attr) or next((h for h in headers if norm(h) == norm(attr)), None))
                if not c or not (row.get(c) or "").strip():
                    missing.append(attr)
            if missing:
                fails.append(f"{tag}: category {cat!r} requires {', '.join(missing)}, missing or empty")
            else:
                counts["attrs"] += 1

    for g14, where in seen.items():
        if len(where) > 1:
            fails.append(f"GTIN {g14} (as GTIN-14) is on {len(where)} rows: "
                         + "; ".join(f"row {r} as {raw}" for r, raw in where))

    print(f"checked: {counts['gtin']} of {len(rows)} GTINs valid, {counts['unit']} unit codes known, "
          f"{counts['pack']} pack sizes add up, {counts['attrs']} rows with all required attributes")
    for f in fails:
        print(f"FAIL {f}")
    for u in unverified:
        print(f"NOT VERIFIED {u}")
    for w in warns:
        print(f"WARN {w}")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s) in {len(rows)} rows")
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} check(s) could not run")
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
