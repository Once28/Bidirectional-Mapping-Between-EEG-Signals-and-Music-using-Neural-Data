#!/usr/bin/env python3
"""Check a price list across pack sizes and channels: per-unit inversions, ladder gaps, one price per SKU. Read-only.

  price_pack_check.py prices.csv
  price_pack_check.py prices.csv --min-gap 5 --max-gap 30 --max-spread 15
  price_pack_check.py prices.csv --map family="Range" --map size="Net content"
  price_pack_check.py prices.csv --out unit-prices.csv        also write every price per unit to a NEW file

Input: a CSV with one row per SKU per channel. Columns are found by common names; --map canonical=header
(repeatable) names a column the script missed. Canonical names:
  sku       the item code (required)
  family    the product the pack sizes belong to, e.g. "Oat Crunch" (required)
  channel   where the price applies, e.g. grocery, online (optional; one channel "all" if absent)
  size      net content, "500", "500 g", "1.5l" or "6 x 330 ml" (required)
  unit      g, kg, ml, l, ct ... when size has no unit (see references/units.json)
  count     items in a multipack, multiplies size (optional, default 1)
  price     shelf price for the whole pack (required)
  currency  optional; two currencies in one comparison make it not verified

What it checks:
  inversion   within one family and channel, a bigger pack must not cost more per unit than a smaller one
  ladder gap  the per-unit saving of each next bigger pack is within --min-gap and --max-gap percent
              (defaults from references/ladder-rules.json; they are example settings, replace them)
  same price  one SKU has one price in one channel (two rows that disagree fail)
  spread      one SKU's price across channels differs by at most --max-spread percent of the lowest
Not verified: an unknown unit, mass and volume mixed in one family, an unreadable price or size, mixed currency.
Money is handled with Decimal. It checks the prices you give against limits you set; it is not pricing advice
and says nothing about whether a price is right for the market.

Exit codes: 0 = pass, 1 = fail (inversion, gap out of range, SKU priced two ways, spread too wide),
            2 = not verified (rows it could not compare) or blocked (no file, no rows, columns it cannot map,
                --out file exists). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "ladder-rules.json"
UNITS_FILE = HERE.parent / "references" / "units.json"

ALIASES = {
    "sku": ["sku", "sku_code", "item", "item_code", "product_code", "code", "article", "upc", "gtin"],
    "family": ["family", "product_family", "range", "product", "line", "product_line", "brand_family", "base_product"],
    "channel": ["channel", "retailer", "banner", "outlet", "market", "store_type"],
    "size": ["size", "pack_size", "net_content", "net_contents", "net_weight", "volume", "weight", "content"],
    "unit": ["unit", "uom", "size_unit", "unit_of_measure"],
    "count": ["count", "pack_count", "multipack", "units_per_pack", "pieces", "qty_per_pack"],
    "price": ["price", "shelf_price", "rsp", "retail_price", "srp", "list_price", "price_each"],
    "currency": ["currency", "ccy", "curr"],
}
REQUIRED = ["sku", "family", "size", "price"]
SIZE_RE = re.compile(r"^\s*(?:(\d+)\s*[x×*]\s*)?(\d+(?:\.\d+)?)\s*([a-zA-Z]+)?\s*$")


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def money(text):
    s = str(text or "").strip()
    if not s:
        raise ValueError("empty")
    s = re.sub(r"^[^\d\-\.]+", "", s).replace(",", "").replace(" ", "")
    try:
        v = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    if v <= 0:
        raise ValueError(text)
    return v


def pct(d):
    return f"{d.quantize(Decimal('0.01'), ROUND_HALF_UP)}%"


def load_json(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))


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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prices", type=pathlib.Path, help="CSV, one row per SKU per channel")
    ap.add_argument("--min-gap", help="smallest per-unit saving, percent, for the next bigger pack")
    ap.add_argument("--max-gap", help="largest per-unit saving, percent, for the next bigger pack")
    ap.add_argument("--max-spread", help="largest price spread of one SKU across channels, percent")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column")
    ap.add_argument("--out", type=pathlib.Path, help="write price per unit for every row to this NEW CSV")
    args = ap.parse_args()

    if not args.prices.exists():
        print(f"blocked: {args.prices} does not exist")
        return 2
    if args.prices.is_dir():
        print(f"blocked: {args.prices} is a folder; give one CSV file")
        return 2
    if args.out and args.out.exists():
        print(f"blocked: {args.out} exists; the script does not overwrite files, give a new name")
        return 2

    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = m.split("=", 1)
        if k.strip() not in ALIASES:
            print(f"blocked: --map {k.strip()!r} is not a canonical name; use one of {', '.join(ALIASES)}")
            return 2
        mapping[k.strip()] = v.strip()

    rules = load_json(RULES_FILE)
    units_ref = load_json(UNITS_FILE)
    units = {k: (v["value"]["base"], Decimal(v["value"]["factor"])) for k, v in units_ref["units"].items()}
    per = {k: Decimal(v["value"]) for k, v in units_ref["per"].items()}
    try:
        min_gap = Decimal(args.min_gap or rules["min_gap_percent"]["value"])
        max_gap = Decimal(args.max_gap or rules["max_gap_percent"]["value"])
        max_spread = Decimal(args.max_spread or rules["max_channel_spread_percent"]["value"])
    except InvalidOperation:
        print("blocked: --min-gap, --max-gap and --max-spread take numbers (percent)")
        return 2
    if min_gap > max_gap:
        print(f"blocked: --min-gap {min_gap} is larger than --max-gap {max_gap}")
        return 2

    try:
        with open(args.prices, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {args.prices}: {exc}")
        return 2
    cols = map_headers(headers, mapping)
    missing = [c for c in REQUIRED if c not in cols]
    if missing:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no column for {', '.join(missing)}; name it with " +
              " ".join(f'--map {c}="<header>"' for c in missing))
        return 2
    if not rows:
        print(f"blocked: no price rows in {args.prices}")
        return 2

    print(f"checked file: {args.prices} ({len(rows)} rows)")
    print("columns used: " + ", ".join(f"{c}={cols[c]}" for c in ALIASES if c in cols))
    src = "command line" if (args.min_gap or args.max_gap or args.max_spread) else "references/ladder-rules.json"
    print(f"limits: ladder gap {min_gap}% to {max_gap}%, channel spread up to {max_spread}% (from {src}; "
          f"verified {str(rules.get('verified', False)).lower()}: example settings, replace with your own)")

    fails, unverified, warns = [], [], []
    items = []  # dicts: sku family channel base qty price currency row
    for i, row in enumerate(rows, 2):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else ""
        sku, family = get("sku"), get("family")
        channel = get("channel") or "all"
        if not sku and not family and not get("price"):
            continue
        if not sku or not family:
            unverified.append(f"row {i}: no {'sku' if not sku else 'family'}; left out")
            continue
        try:
            price = money(get("price"))
        except ValueError:
            unverified.append(f"{sku} ({channel}) row {i}: unreadable price {get('price')!r}")
            continue
        m = SIZE_RE.match(get("size"))
        if not m:
            unverified.append(f"{sku} ({channel}) row {i}: unreadable size {get('size')!r}")
            continue
        mult = Decimal(m.group(1) or "1")
        try:
            mult *= Decimal(get("count") or "1")
        except InvalidOperation:
            unverified.append(f"{sku} ({channel}) row {i}: unreadable count {get('count')!r}")
            continue
        unit = (m.group(3) or get("unit") or "").lower()
        if unit not in units:
            unverified.append(f"{sku} ({channel}) row {i}: unit {unit or '(none)'!r} is not in references/units.json")
            continue
        base, factor = units[unit]
        qty = Decimal(m.group(2)) * factor * mult
        if qty <= 0:
            unverified.append(f"{sku} ({channel}) row {i}: size is zero")
            continue
        items.append(dict(sku=sku, family=family, channel=channel, base=base, qty=qty, price=price,
                          currency=get("currency").upper(), row=i, size=get("size") + (f" {get('unit')}" if not m.group(3) and get("unit") else "")))

    # same SKU, same channel: one price
    by_sku_ch = defaultdict(list)
    for it in items:
        by_sku_ch[(it["sku"], it["channel"])].append(it)
    conflicted = set()
    for (sku, ch), its in by_sku_ch.items():
        prices = sorted({it["price"] for it in its})
        if len(prices) > 1:
            conflicted.add((sku, ch))
            rws = ", ".join(str(it["row"]) for it in its)
            fails.append(f"{sku} in {ch}: priced two ways ({' and '.join(str(p) for p in prices)}, rows {rws}); "
                         f"left out of the ladder for {ch}")
    one = {}
    for key, its in by_sku_ch.items():
        if key not in conflicted:
            one[key] = its[0]

    # ladder per family and channel
    groups = defaultdict(list)
    for (sku, ch), it in one.items():
        groups[(it["family"], ch)].append(it)
    compared = 0
    for (family, ch), its in sorted(groups.items()):
        bases = {it["base"] for it in its}
        currs = {it["currency"] for it in its if it["currency"]}
        if len(bases) > 1:
            unverified.append(f"{family} in {ch}: sizes mix {' and '.join(sorted(bases))}; per-unit prices not compared")
            continue
        if len(currs) > 1:
            unverified.append(f"{family} in {ch}: prices in {' and '.join(sorted(currs))}; not compared")
            continue
        base = bases.pop()
        unit_per = per.get(base, Decimal("1"))
        its.sort(key=lambda it: (it["qty"], it["sku"]))
        for it in its:
            it["ppu"] = it["price"] / it["qty"] * unit_per
        label = f"per {unit_per} {base}" if unit_per != 1 else f"per {base}"
        ladder = " -> ".join(f"{it['sku']} {it['ppu'].quantize(Decimal('0.0001'), ROUND_HALF_UP)}" for it in its)
        print(f"ladder {family} / {ch} ({label}, small to big): {ladder}")
        for small, big in zip(its, its[1:]):
            if big["qty"] == small["qty"]:
                if big["ppu"] != small["ppu"]:
                    warns.append(f"{family} in {ch}: {small['sku']} and {big['sku']} are the same size at different prices")
                continue
            compared += 1
            sp = small["ppu"].quantize(Decimal("0.0001"), ROUND_HALF_UP)
            bp = big["ppu"].quantize(Decimal("0.0001"), ROUND_HALF_UP)
            gap = (small["ppu"] - big["ppu"]) / small["ppu"] * 100
            if big["ppu"] > small["ppu"]:
                fails.append(f"{family} in {ch}: inversion, {big['sku']} (bigger) costs {bp} {label}, more than "
                             f"{small['sku']} at {sp}")
            elif gap < min_gap:
                fails.append(f"{family} in {ch}: gap too small, {big['sku']} saves {pct(gap)} {label} on "
                             f"{small['sku']} ({bp} vs {sp}); the floor is {min_gap}%")
            elif gap > max_gap:
                fails.append(f"{family} in {ch}: gap too wide, {big['sku']} saves {pct(gap)} {label} on "
                             f"{small['sku']} ({bp} vs {sp}); the ceiling is {max_gap}%")
            if big["price"] < small["price"]:
                warns.append(f"{family} in {ch}: {big['sku']} (bigger) has a lower shelf price than {small['sku']}")

    # same SKU across channels
    by_sku = defaultdict(list)
    for (sku, ch), it in one.items():
        by_sku[sku].append(it)
    spread_checked = 0
    for sku, its in sorted(by_sku.items()):
        if len(its) < 2:
            continue
        currs = {it["currency"] for it in its if it["currency"]}
        if len(currs) > 1:
            unverified.append(f"{sku}: channels price it in {' and '.join(sorted(currs))}; spread not checked")
            continue
        spread_checked += 1
        lo = min(its, key=lambda it: it["price"])
        hi = max(its, key=lambda it: it["price"])
        spread = (hi["price"] - lo["price"]) / lo["price"] * 100
        if spread > max_spread:
            fails.append(f"{sku}: channel spread {pct(spread)} ({lo['channel']} {lo['price']}, {hi['channel']} "
                         f"{hi['price']}); the limit is {max_spread}%")

    print(f"checked: {len(items)} priced rows, {len(groups)} family/channel ladders, {compared} size steps, "
          f"{spread_checked} SKUs sold in more than one channel")

    if args.out:
        with open(args.out, "x", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["sku", "family", "channel", "row", "price", "base_quantity", "base_unit", "price_per_unit_shown"])
            for it in items:
                ppu = it.get("ppu")
                w.writerow([it["sku"], it["family"], it["channel"], it["row"], it["price"], it["qty"], it["base"],
                            "" if ppu is None else ppu.quantize(Decimal("0.0001"), ROUND_HALF_UP)])
        print(f"wrote: {args.out}")

    for w in warns:
        print(f"WARN {w}")
    for f in fails:
        print(f"FAIL {f}")
    for u in unverified:
        print(f"NOT VERIFIED {u}")

    if fails:
        print(f"RESULT fail: {len(fails)} problem(s), first: {fails[0]}")
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} row(s) or group(s) not compared, first: {unverified[0]}")
        return 2
    if compared == 0 and spread_checked == 0:
        print("no family has two sizes in one channel and no SKU is in two channels: nothing to compare")
    else:
        print("no inversions, every ladder gap in range, each SKU has one price per channel")
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
