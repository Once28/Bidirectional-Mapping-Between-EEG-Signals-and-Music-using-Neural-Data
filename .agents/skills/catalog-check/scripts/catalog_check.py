#!/usr/bin/env python3
"""Check a product catalog export for completeness, duplicates, broken variants and bad numbers. Read-only.

  catalog_check.py products.csv                        one row per product or variant
  catalog_check.py products.json                       a list of product objects, or {"products": [...]}
  catalog_check.py products.csv --map sku="Item code" --map stock="Qty on hand"
  catalog_check.py products.csv --option Colour --option Size --json-out .mstack/catalog-report.json

What it checks, per row:
  fields      the fields in references/required-fields.json (title, price, image, stock, category) are filled;
              a variant may take title, image and category from its parent row
  sku         every row has a SKU; no SKU is used twice
  titles      no two products (two different families) share a title; variants of one parent may share it
  price       a plain number (a leading currency sign or a trailing 3-letter code is allowed), above zero
              unless --allow-zero-price, with at most --decimals decimals (default 2); Decimal maths only
  stock       a whole number, zero or more; zero stock is listed for information
  variants    a row with a parent value is a variant; its parent is a product row or is shared by other
              variants; it has at least one option value; no two variants of one parent have the same
              option values; option names are the same across a parent's variants (a warning)
  images      a value that is not an http(s) URL or an image file name is a warning; links are not fetched

Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: sku title price image stock category parent currency.
Option columns are option1..option3 (or "option1 value"), color, colour, size, material, style, plus any
--option NAME. In JSON, an "options" object on a product ({"size": "M"}) is read as well.

Exit codes: 0 = pass, 1 = fail (a missing field, duplicate SKU or title, bad price or stock, broken variant),
            2 = not verified (variants found but no option columns, so their options could not be compared)
                or blocked (no file, no products, no SKU or other required column, bad arguments).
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
REQUIRED_FILE = HERE.parent / "references" / "required-fields.json"

ALIASES = {
    "sku": ["sku", "variant_sku", "item_sku", "product_code", "item_code", "id", "product_id", "item_id"],
    "title": ["title", "name", "product_name", "product_title", "item_name"],
    "price": ["price", "variant_price", "sale_price", "unit_price", "list_price", "regular_price"],
    "image": ["image", "image_url", "image_src", "image_link", "picture", "main_image", "variant_image", "images"],
    "stock": ["stock", "quantity", "qty", "inventory", "inventory_quantity", "variant_inventory_qty", "stock_qty",
              "on_hand", "stock_level"],
    "category": ["category", "product_type", "type", "product_category", "collection", "department"],
    "parent": ["parent", "parent_sku", "parent_id", "item_group_id", "group_id", "handle", "parent_code"],
    "currency": ["currency", "ccy", "curr"],
}
OPTION_NAMES = ["option1", "option2", "option3", "option1_value", "option2_value", "option3_value",
                "color", "colour", "size", "material", "style"]
NUMBER = re.compile(r"^-?\d+(\.\d+)?$")
IMAGE_EXT = re.compile(r"\.(jpe?g|png|gif|webp|avif|svg|tiff?|bmp)(\?.*)?$", re.I)


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def map_headers(headers, mapping):
    """Return canonical -> actual header."""
    found = {}
    normed = {norm(h): h for h in headers}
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


def text(v):
    if v is None:
        return ""
    if isinstance(v, list):
        v = v[0] if v else ""
        if isinstance(v, dict):
            v = v.get("src") or v.get("url") or ""
    return str(v).strip()


def read_rows(path):
    """Return (rows as dicts of str, headers, where) or raise ValueError."""
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("products") or data.get("items") or []
        if not isinstance(data, list):
            raise ValueError("JSON is not a list of products")
        rows, headers = [], []
        for i, item in enumerate(data, 1):
            if not isinstance(item, dict):
                raise ValueError(f"item {i} is not an object")
            row = {k: v for k, v in item.items() if k != "options"}
            opts = item.get("options")
            if isinstance(opts, dict):
                for k, v in opts.items():
                    row[f"option:{k}"] = v
            for k in row:
                if k not in headers:
                    headers.append(k)
            rows.append(row)
        return rows, headers, "item"
    with open(path, newline="", encoding="utf-8-sig") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        delim = "\t" if sample.count("\t") > sample.count(",") else ","
        reader = csv.DictReader(fh, delimiter=delim)
        headers = reader.fieldnames or []
        rows = list(reader)
    return rows, headers, "row"


def parse_price(raw, decimals):
    """Return (Decimal, None) or (None, reason)."""
    s = raw.strip()
    # a leading currency sign ($, €, ₹, R$) or a 3-letter code with a space ("USD 5"); a trailing " USD"
    s = re.sub(r"^(-?)(?:[^\w\s.\-]{1,2}|[A-Za-z]{1,2}[^\w\s.\-]|[A-Za-z]{3}\s)\s*", r"\1", s)
    s = re.sub(r"\s+[A-Za-z]{3}$", "", s)
    if not NUMBER.match(s):
        return None, f"'{raw}' is not a plain number"
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None, f"'{raw}' is not a number"
    if "." in s and len(s.split(".")[1]) > decimals:
        return value, f"'{raw}' has more than {decimals} decimals"
    return value, None


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="a CSV (or TSV) of products, or a .json list of products")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--option", action="append", default=[], metavar="HEADER", help="a variant option column (repeatable)")
    p.add_argument("--decimals", type=int, default=2, help="most decimals a price may have (default 2)")
    p.add_argument("--allow-zero-price", action="store_true", help="accept a price of 0 (free items)")
    p.add_argument("--json-out", help="write the findings to this NEW file (refuses to overwrite)")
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
        k, v = (x.strip() for x in m.split("=", 1))
        if k not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(ALIASES)}")
            return 2
        mapping[k] = v
    out = pathlib.Path(args.json_out) if args.json_out else None
    if out and out.exists():
        print(f"blocked: {out} exists; the report is never written over a file. Pick a new name")
        return 2

    try:
        req = json.loads(REQUIRED_FILE.read_text(encoding="utf-8"))["fields"]
        required = list(req["value"])
    except (OSError, ValueError, KeyError) as exc:
        print(f"blocked: cannot read {REQUIRED_FILE}: {exc}")
        return 2
    if not req.get("verified"):
        print(f"note: the required field list is an mstack default, not a channel rule (checked {req.get('checked')})")

    try:
        rows, headers, where = read_rows(src)
    except (OSError, ValueError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    if not rows:
        print(f"blocked: no products in {src}")
        return 2
    cols = map_headers(headers, mapping)
    missing_cols = [c for c in ["sku"] + required if c not in cols]
    if missing_cols:
        print(f"columns seen: {', '.join(headers)}")
        hints = " ".join(f'--map {c}="<header>"' for c in missing_cols)
        print(f"blocked: no column found for {', '.join(missing_cols)}; name it with {hints}")
        return 2

    normed = {norm(h): h for h in headers}
    opt_cols = []
    for o in args.option:
        h = o if o in headers else normed.get(norm(o))
        if not h:
            print(f"blocked: --option {o!r} is not a column; columns seen: {', '.join(headers)}")
            return 2
        opt_cols.append(h)
    for n in OPTION_NAMES:
        h = normed.get(n)
        if h and h not in opt_cols and h not in cols.values():
            opt_cols.append(h)
    opt_cols += [h for h in headers if str(h).startswith("option:") and h not in opt_cols]

    print(f"checked {len(rows)} {where}s in {src.name}")
    print("columns: " + ", ".join(f"{c}={cols[c]}" for c in cols))
    print("option columns: " + (", ".join(opt_cols) if opt_cols else "none"))

    alts = {c: [cols[c]] + ([] if c in mapping else
                            [normed[n] for n in ALIASES[c] if n in normed and normed[n] != cols[c]
                             and normed[n] not in [cols[o] for o in cols if o != c]])
            for c in cols}

    def get(r, c):
        """The first filled value among the column found for c and its other aliases (JSON keys vary)."""
        for h in alts.get(c, []):
            v = text(r.get(h))
            if v:
                return v
        return ""
    fails, warns, unverified, infos = [], [], [], []
    by_sku, label = {}, {}
    for i, r in enumerate(rows, 2 if where == "row" else 1):
        sku = get(r, "sku")
        label[i] = f"{where} {i}" + (f" ({sku})" if sku else "")
        if not sku:
            fails.append(f"{where} {i}: no SKU")
            continue
        by_sku.setdefault(sku, []).append(i)
    for sku, where_list in by_sku.items():
        if len(where_list) > 1:
            fails.append(f"SKU {sku}: duplicate, used on {where} " + ", ".join(map(str, where_list)))

    row_of = {i: r for i, r in enumerate(rows, 2 if where == "row" else 1)}
    sku_row = {sku: row_of[w[0]] for sku, w in by_sku.items()}
    parents = {}
    for i, r in row_of.items():
        par = get(r, "parent")
        if par and par != get(r, "sku"):
            parents.setdefault(par, []).append(i)

    # required fields
    for i, r in row_of.items():
        par = get(r, "parent")
        parent_row = sku_row.get(par) if par else None
        is_parent = get(r, "sku") in parents
        for c in required:
            if get(r, c):
                continue
            if c in ("price", "stock") and is_parent:
                continue  # a parent row with variants is not sold itself; its variants carry price and stock
            if c in ("title", "image", "category") and par and (
                    (parent_row is not None and get(parent_row, c)) or
                    any(get(row_of[j], c) for j in parents.get(par, []) if j != i)):
                continue
            fails.append(f"{label[i]}: {c} is empty")

    # titles
    families = {}
    for i, r in row_of.items():
        t = re.sub(r"\s+", " ", get(r, "title").lower())
        if not t:
            continue
        fam = get(r, "parent") or get(r, "sku") or f"#{i}"
        families.setdefault(t, {}).setdefault(fam, []).append(i)
    for t, fams in families.items():
        # a family is a parent SKU with its variants, or a standalone product; one family may repeat a title
        if len(fams) > 1:
            rows_list = sorted(sum(fams.values(), []))
            shown = get(row_of[rows_list[0]], "title")
            fails.append(f"title '{shown}': duplicate across products on {where} " + ", ".join(map(str, rows_list)))

    # price and stock
    zero_stock = []
    for i, r in row_of.items():
        raw = get(r, "price")
        if raw:
            value, why = parse_price(raw, args.decimals)
            if why:
                fails.append(f"{label[i]}: price {why}")
            elif value < 0:
                fails.append(f"{label[i]}: price {value} is below zero")
            elif value == 0 and not args.allow_zero_price:
                fails.append(f"{label[i]}: price is 0 (use --allow-zero-price if the item is free)")
        raw = get(r, "stock")
        if raw:
            s = raw.replace(" ", "")
            if re.fullmatch(r"-?\d+(\.0+)?", s):
                n = int(Decimal(s))
                if n < 0:
                    fails.append(f"{label[i]}: stock {raw} is below zero")
                elif n == 0:
                    zero_stock.append(get(r, "sku") or str(i))
            else:
                fails.append(f"{label[i]}: stock '{raw}' is not a whole number")
        img = get(r, "image")
        if img and not (re.match(r"^https?://\S+$", img) or IMAGE_EXT.search(img)):
            warns.append(f"{label[i]}: image '{img}' is neither an http(s) URL nor an image file name")

    # variants
    variant_count = sum(len(v) for v in parents.values())
    for par, members in parents.items():
        if par not in sku_row and len(members) < 2:
            fails.append(f"{label[members[0]]}: parent '{par}' is not a product and no other variant shares it")
        if not opt_cols:
            continue
        combos, names = {}, set()
        for i in members:
            vals = tuple((h, text(row_of[i].get(h)).lower()) for h in opt_cols if text(row_of[i].get(h)))
            if not vals:
                fails.append(f"{label[i]}: variant of '{par}' has no option values")
                continue
            names.add(tuple(h for h, _ in vals))
            combos.setdefault(vals, []).append(i)
        for vals, where_list in combos.items():
            if len(where_list) > 1:
                desc = ", ".join(f"{h}={v}" for h, v in vals)
                fails.append(f"parent '{par}': variants on {where} " + ", ".join(map(str, where_list)) +
                             f" have the same options ({desc})")
        if len(names) > 1:
            warns.append(f"parent '{par}': variants use different option columns: " +
                         "; ".join(sorted("+".join(n) for n in names)))
    if variant_count and not opt_cols:
        unverified.append(f"{variant_count} variants found but no option columns; their options were not compared "
                          f"(name them with --option)")

    print(f"products: {len(rows)}, variants: {variant_count} under {len(parents)} parents, distinct SKUs: {len(by_sku)}")
    if zero_stock:
        infos.append(f"{len(zero_stock)} out of stock: " + ", ".join(zero_stock[:20]) + (" ..." if len(zero_stock) > 20 else ""))
    infos.append("image links were not fetched; a broken link is not caught here")
    for f in fails:
        print(f"FAIL {f}")
    for u in unverified:
        print(f"NOT VERIFIED {u}")
    for w in warns:
        print(f"WARN {w}")
    for n in infos:
        print(f"INFO {n}")

    if out:
        try:
            with open(out, "x", encoding="utf-8") as fh:
                json.dump({"source": str(src), "fail": fails, "not_verified": unverified, "warn": warns,
                           "info": infos}, fh, indent=2)
            print(f"report written to {out}")
        except OSError as exc:
            print(f"blocked: cannot write {out}: {exc}")
            return 2

    if fails:
        print(f"RESULT fail: {len(fails)} problem(s) in {len(rows)} {where}s")
        return 1
    if unverified:
        print(f"RESULT not verified: {'; '.join(unverified)}")
        return 2
    print(f"RESULT pass: {len(rows)} {where}s complete, no duplicate SKUs or titles, prices and stock valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
