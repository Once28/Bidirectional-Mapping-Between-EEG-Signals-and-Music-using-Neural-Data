#!/usr/bin/env python3
"""Check shipment records: addresses, weights and dimensions, HS codes, Incoterms and dates. Read-only.

  shipment_check.py shipments.csv                      one row per shipment (or per package)
  shipment_check.py shipments.json                     a JSON list of flat shipment objects
  shipment_check.py shipments.csv --max-weight-kg 1000 --max-side-cm 300 --as-of 2026-12-10
  shipment_check.py shipments.csv --map to_postal="Zip" --skip dimensions

What it checks, per shipment:
  ids         every row has a shipment id; the same id twice is a duplicate (a fail)
  address     ship-to (and ship-from, if those columns exist) has every part in
              references/shipment-rules.json (name, line1, city, postal, country); the country is an
              ISO 3166-1 alpha-2 code from references/country-codes.json; the postal code fits the
              pattern for that country where one is listed
  weight      greater than zero and not above --max-weight-kg (kg, g, lb, oz read from a unit column)
  dimensions  length, width and height each greater than zero and not above --max-side-cm (cm, mm, in)
  hs code     digits only after dots and spaces are removed, 6, 8 or 10 digits, chapter 01-97 and not 77;
              required when ship-from and ship-to countries differ
  incoterm    the first word is one of the 11 Incoterms 2020 rules; older terms (DAT, DDU) fail with the
              2020 rule usually used instead; a sea-only rule with mode air or road is a warning;
              required on international shipments
  dates       order date <= ship date <= delivery date; a delivery date after --as-of is a warning

It checks format and order against the lists in references/, all marked unverified there. It does not
check that an HS code is the right classification for the goods, or that an address exists. Not customs
or legal advice; a licensed customs broker or trade compliance person signs off.

Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: id order_date ship_date delivery_date weight weight_unit length width height dim_unit
hs_code incoterm mode, and to_/from_ + name line1 city state postal country.
A check whose columns are all missing is not verified unless --skip <check> says it does not apply.

Exit codes: 0 = pass, 1 = fail, 2 = not verified (a value it could not read, a check with no columns)
            or blocked (no file, no rows, no id column). The last line printed is the result.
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
REF = HERE.parent / "references"

PARTS = ["name", "line1", "city", "state", "postal", "country"]
PART_ALIASES = {
    "name": ["name", "company", "contact", "consignee", "shipper"],
    "line1": ["line1", "address", "address1", "address_line1", "street", "addr1"],
    "city": ["city", "town"],
    "state": ["state", "province", "region", "county"],
    "postal": ["postal", "postal_code", "postcode", "zip", "zip_code", "pin", "pincode"],
    "country": ["country", "country_code", "ctry"],
}
ALIASES = {
    "id": ["shipment_id", "shipment", "id", "shipment_no", "tracking", "tracking_number", "awb", "reference", "ref"],
    "order_date": ["order_date", "ordered", "ordered_on", "po_date"],
    "ship_date": ["ship_date", "shipped", "shipped_on", "dispatch_date", "pickup_date"],
    "delivery_date": ["delivery_date", "delivered", "delivered_on", "pod_date"],
    "weight": ["weight", "gross_weight", "weight_kg", "wt"],
    "weight_unit": ["weight_unit", "wt_unit", "uom_weight"],
    "length": ["length", "len", "length_cm", "l"],
    "width": ["width", "wid", "width_cm", "w"],
    "height": ["height", "ht", "height_cm", "h"],
    "dim_unit": ["dim_unit", "dimension_unit", "uom_dim"],
    "hs_code": ["hs_code", "hs", "hts", "hts_code", "tariff_code", "commodity_code"],
    "incoterm": ["incoterm", "incoterms", "terms_of_delivery", "delivery_terms"],
    "mode": ["mode", "transport_mode", "ship_mode"],
}
for side, words in (("to", ["to", "ship_to", "dest", "destination", "consignee", "recipient"]),
                    ("from", ["from", "ship_from", "origin", "shipper", "sender"])):
    for part, names in PART_ALIASES.items():
        ALIASES[f"{side}_{part}"] = [f"{w}_{n}" for w in words for n in names]
CHECKS = ["address", "weight", "dimensions", "hs", "incoterm", "dates"]
TO_KG = {"kg": Decimal(1), "kgs": Decimal(1), "g": Decimal("0.001"), "lb": Decimal("0.45359237"),
         "lbs": Decimal("0.45359237"), "oz": Decimal("0.028349523125")}
TO_CM = {"cm": Decimal(1), "mm": Decimal("0.1"), "m": Decimal(100), "in": Decimal("2.54"), "inch": Decimal("2.54")}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def num(text):
    if text is None or str(text).strip() == "":
        return None
    try:
        return Decimal(str(text).strip().replace(",", ""))
    except InvalidOperation:
        raise ValueError(text)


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


def load_rows(src):
    if src.suffix.lower() == ".json":
        data = json.loads(src.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("shipments", [data])
        rows = [r for r in data if isinstance(r, dict)]
        headers = sorted({k for r in rows for k in r})
        return [{k: ("" if v is None else str(v)) for k, v in r.items()} for r in rows], headers, 1
    with open(src, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        return list(reader), reader.fieldnames or [], 2


def ref(name):
    return json.loads((REF / name).read_text(encoding="utf-8"))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="a CSV of shipments, or a .json list of shipment objects")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--skip", action="append", default=[], choices=CHECKS, help="a check that does not apply (repeatable)")
    p.add_argument("--max-weight-kg", help="heaviest accepted weight in kg (default from references)")
    p.add_argument("--max-side-cm", help="longest accepted side in cm (default from references)")
    p.add_argument("--weight-unit", default="kg", help="unit when there is no unit column: kg g lb oz (default kg)")
    p.add_argument("--dim-unit", default="cm", help="unit when there is no unit column: cm mm m in (default cm)")
    p.add_argument("--as-of", help="today for the future-delivery warning (default today), YYYY-MM-DD")
    p.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the dates (default %%Y-%%m-%%d)")
    args = p.parse_args()

    src = pathlib.Path(args.source)
    if not src.is_file():
        print(f"blocked: {src} does not exist or is not a file")
        return 2
    mapping = {}
    for m in args.map:
        k, sep, v = m.partition("=")
        if not sep or k.strip() not in ALIASES:
            print(f"blocked: --map {m!r} is not CANON=HEADER with a canonical name; use one of: {', '.join(ALIASES)}")
            return 2
        mapping[k.strip()] = v.strip()
    try:
        rules, countries = ref("shipment-rules.json"), ref("country-codes.json")
        as_of = datetime.date.fromisoformat(args.as_of) if args.as_of else datetime.date.today()
        max_kg = Decimal(args.max_weight_kg or rules["max_weight_kg"]["value"])
        max_cm = Decimal(args.max_side_cm or rules["max_side_cm"]["value"])
    except (OSError, ValueError, KeyError, InvalidOperation) as exc:
        print(f"blocked: bad option or reference file: {exc}")
        return 2
    if args.weight_unit.lower() not in TO_KG or args.dim_unit.lower() not in TO_CM:
        print(f"blocked: unknown unit; weight units {', '.join(TO_KG)}, dimension units {', '.join(TO_CM)}")
        return 2
    try:
        rows, headers, first = load_rows(src)
    except (OSError, ValueError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    cols = map_headers(headers, mapping)
    if not rows:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no shipments found in {src}")
        return 2
    if "id" not in cols:
        print(f"columns seen: {', '.join(headers)}")
        print("blocked: no shipment id column found; name it with --map id=<header>")
        return 2

    alpha2 = set(countries["alpha2"]["value"])
    mistakes = countries["common_mistakes"]["value"]
    incoterms = set(rules["incoterms_2020"]["value"])
    sea_only = set(rules["incoterms_sea_only"]["value"])
    retired = rules["incoterms_retired"]["value"]
    hs_len = rules["hs_lengths"]["value"]
    ch = rules["hs_chapters"]["value"]
    required = rules["required_address_parts"]["value"]
    patterns = rules["postal_patterns"]["value"]
    has_from = any(f"from_{x}" in cols for x in PARTS)

    print(f"shipment check: {len(rows)} shipments from {src}")
    print(f"limits: weight 0 < w <= {max_kg} kg, each side 0 < s <= {max_cm} cm; "
          f"lists: Incoterms 2020, HS 6/8/10 digits, {len(alpha2)} country codes (all unverified, see references/)")
    fails, unverified, warns = [], [], []
    need = {"address": ["to_country", "to_line1", "to_city", "to_postal"], "weight": ["weight"],
            "dimensions": ["length", "width", "height"], "hs": ["hs_code"], "incoterm": ["incoterm"],
            "dates": ["order_date", "ship_date", "delivery_date"]}
    active = []
    for check in CHECKS:
        if check in args.skip:
            print(f"  skip {check} (--skip)")
        elif not any(c in cols for c in need[check]):
            unverified.append(f"{check}: no column found ({', '.join(need[check])}); use --map, or --skip {check} if it does not apply")
        else:
            active.append(check)
            print(f"  check {check}: {', '.join(cols[c] for c in need[check] if c in cols)}")

    seen, clean = {}, 0
    for i, row in enumerate(rows, first):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else ""
        sid = get("id")
        tag = sid or f"row {i}"
        bad, nv = [], []
        if not sid:
            bad.append("no shipment id")
        elif sid in seen:
            fails.append(f"{sid}: duplicate shipment id (rows {seen[sid]} and {i})")
            bad.append("duplicate")
        else:
            seen[sid] = i
        ctry = {}
        if "address" in active:
            for side in (["to", "from"] if has_from else ["to"]):
                missing = [x for x in required if not get(f"{side}_{x}")]
                if missing:
                    bad.append(f"ship-{side} address missing {', '.join(missing)}")
                c = get(f"{side}_country").upper()
                if c:
                    if c in mistakes:
                        bad.append(f"ship-{side} country {c!r} is not an ISO 3166-1 alpha-2 code; did you mean {mistakes[c]}?")
                    elif not re.fullmatch(r"[A-Z]{2}", c):
                        bad.append(f"ship-{side} country {c!r} is not a two-letter ISO 3166-1 alpha-2 code")
                    elif c not in alpha2:
                        bad.append(f"ship-{side} country {c!r} is not in references/country-codes.json")
                    else:
                        ctry[side] = c
                        pc = get(f"{side}_postal").upper()
                        if pc and c in patterns and not re.fullmatch(patterns[c], pc):
                            bad.append(f"ship-{side} postal code {pc!r} does not fit the {c} pattern")
        intl = "to" in ctry and "from" in ctry and ctry["to"] != ctry["from"]
        if "weight" in active:
            unit = (get("weight_unit") or args.weight_unit).lower()
            try:
                w = num(get("weight"))
                if w is None:
                    bad.append("no weight")
                elif unit not in TO_KG:
                    nv.append(f"weight unit {unit!r} not known")
                else:
                    kg = w * TO_KG[unit]
                    if kg <= 0:
                        bad.append(f"weight {w} {unit} is not above zero")
                    elif kg > max_kg:
                        bad.append(f"weight {w} {unit} ({kg.quantize(Decimal('0.01'))} kg) is above the {max_kg} kg limit")
            except ValueError as exc:
                nv.append(f"unreadable weight {exc}")
        if "dimensions" in active:
            unit = (get("dim_unit") or args.dim_unit).lower()
            for d in ("length", "width", "height"):
                try:
                    v = num(get(d))
                except ValueError as exc:
                    nv.append(f"unreadable {d} {exc}")
                    continue
                if v is None:
                    bad.append(f"no {d}")
                elif unit not in TO_CM:
                    nv.append(f"dimension unit {unit!r} not known")
                    break
                elif v <= 0:
                    bad.append(f"{d} {v} {unit} is not above zero")
                elif v * TO_CM[unit] > max_cm:
                    bad.append(f"{d} {v} {unit} is above the {max_cm} cm limit")
        if "hs" in active:
            raw = get("hs_code")
            digits = re.sub(r"[.\s-]", "", raw)
            if not raw:
                if intl:
                    bad.append(f"no HS code on an international shipment ({ctry['from']} to {ctry['to']})")
            elif not digits.isdigit():
                bad.append(f"HS code {raw!r} has characters other than digits")
            elif len(digits) not in hs_len:
                bad.append(f"HS code {raw!r} has {len(digits)} digits; expected {', '.join(map(str, hs_len))}")
            else:
                chap = int(digits[:2])
                if chap < ch["min"] or chap > ch["max"] or chap in ch["reserved"]:
                    bad.append(f"HS code {raw!r} is in chapter {digits[:2]}, which is not a valid HS chapter")
        if "incoterm" in active:
            raw = get("incoterm")
            term = raw.split()[0].upper().rstrip(",") if raw else ""
            if not term:
                if intl:
                    bad.append("no Incoterm on an international shipment")
            elif term in retired:
                bad.append(f"Incoterm {term} is not an Incoterms 2020 rule; {retired[term]} is the 2020 rule usually used instead")
            elif term not in incoterms:
                bad.append(f"Incoterm {raw!r} is not one of the Incoterms 2020 rules")
            elif term in sea_only and get("mode").lower() in ("air", "road", "truck", "courier", "rail"):
                warns.append(f"{tag}: {term} is a sea and inland waterway rule but the mode is {get('mode')}")
        if "dates" in active:
            dates = {}
            for d in ("order_date", "ship_date", "delivery_date"):
                t = get(d)
                if t:
                    try:
                        dates[d] = datetime.datetime.strptime(t, args.date_format).date()
                    except ValueError:
                        nv.append(f"unreadable {d.replace('_', ' ')} {t!r}")
            order = [d for d in ("order_date", "ship_date", "delivery_date") if d in dates]
            for a, b in zip(order, order[1:]):
                if dates[b] < dates[a]:
                    bad.append(f"{b.replace('_', ' ')} {dates[b]} is before the {a.replace('_', ' ')} {dates[a]}")
            if "delivery_date" in dates and dates["delivery_date"] > as_of:
                warns.append(f"{tag}: delivery date {dates['delivery_date']} is after {as_of}")
        for b in bad:
            if b != "duplicate":
                fails.append(f"{tag}: {b}")
        for n in nv:
            unverified.append(f"{tag}: {n}")
        if not bad and not nv:
            clean += 1

    print(f"checked and fine: {clean} of {len(rows)} shipments")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    print("note: formats and order only, against unverified lists in references/; not customs or legal advice")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked")
        return 2
    print(f"RESULT pass: {len(rows)} shipments, addresses, weights, dimensions, codes and dates check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
