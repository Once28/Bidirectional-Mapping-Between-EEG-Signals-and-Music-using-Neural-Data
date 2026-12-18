#!/usr/bin/env python3
"""Check property listings: required fields, valid ranges, price per area against comparables, duplicate addresses. Read-only.

  listing_check.py listings.csv                      one row per listing
  listing_check.py listings.json                     a list of listing objects, or {"listings": [...]}
  listing_check.py listings.csv --group-by city --band 25 --min-comps 3
  listing_check.py listings.csv --comps sold.csv     extra comparables that count for the band but are not checked
  listing_check.py listings.csv --unit sqm --map size="Floor m2" --map id="Ref"

What it checks, per listing:
  fields      the fields in references/required-fields.json are present (address price size beds baths type photos);
              land needs no beds or baths, commercial no beds (same file); at least min_photos photos
  ranges      price and size inside references/ranges.json (or --price-min/--price-max/--size-min/--size-max);
              beds a whole number, baths in steps of 0.5, both inside their range
  type        the type is in references/property-types.json (or --types file); case is ignored
  band        price per area (price / size) within --band percent of the median price per area of the OTHER
              listings in the same group (type, plus each --group-by column). With fewer than --min-comps
              comparables the band is not verified for that listing.
  duplicates  two listings whose addresses match after tidying (case, punctuation, St/Street, Apt/#/Unit),
              and listing ids used twice

Price is read as written, in any currency; mixing sale prices and monthly rents in one group makes the band
meaningless, so group by a column that tells them apart. This is a data check of the user's own listings,
not a valuation or an appraisal.

Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: id address price size beds baths type photos
Photos may be a count, or a list of links separated by ; | , or spaces, or a JSON list.

Exit codes: 0 = pass, 1 = fail (a missing field, a value out of range, an unknown type, price per area outside
            the band, a duplicate address or id),
            2 = not verified (an unreadable number, too few comparables for the band)
                or blocked (no listings, columns it cannot map, a bad option). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
REF = HERE.parent / "references"

ALIASES = {
    "id": ["listing_id", "id", "mls", "mls_number", "mls_id", "ref", "reference", "listing_ref", "listing"],
    "address": ["address", "street_address", "full_address", "property_address", "location_address"],
    "price": ["price", "list_price", "asking_price", "listing_price", "price_amount"],
    "size": ["size", "area", "sqft", "sq_ft", "square_feet", "floor_area", "living_area", "size_sqft", "sqm",
             "size_sqm", "size_m2", "m2", "built_area"],
    "beds": ["beds", "bedrooms", "bed", "br", "bedroom_count"],
    "baths": ["baths", "bathrooms", "bath", "ba", "bathroom_count"],
    "type": ["type", "property_type", "home_type", "kind", "category"],
    "photos": ["photos", "photo_count", "num_photos", "images", "image_urls", "photo_urls", "pictures", "image_count"],
}
AREA_HINTS = ["city", "town", "suburb", "neighbourhood", "neighborhood", "postcode", "zip", "zip_code", "district",
              "purpose", "listing_purpose", "offer_type", "sale_or_rent"]
ABBREV = {"st": "street", "str": "street", "rd": "road", "ave": "avenue", "av": "avenue", "blvd": "boulevard",
          "dr": "drive", "ln": "lane", "ct": "court", "pl": "place", "sq": "square", "hwy": "highway",
          "apt": "unit", "apartment": "unit", "flat": "unit", "suite": "unit", "ste": "unit", "no": "",
          "number": ""}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def number(text):
    """Parse a number; None if empty, ValueError if unreadable. Currency signs and thousands commas are dropped."""
    if text is None:
        return None
    s = str(text).strip()
    if s == "":
        return None
    s = re.sub(r"^[^\d\-\.]+", "", s).replace(",", "").replace(" ", "")
    s = re.sub(r"[^\d\.]+$", "", s)
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(text)


def photo_count(value):
    if value is None:
        return 0
    if isinstance(value, list):
        return len([v for v in value if str(v).strip()])
    s = str(value).strip()
    if s == "":
        return 0
    if re.fullmatch(r"\d+", s):
        return int(s)
    if s.startswith("["):
        try:
            data = json.loads(s)
            if isinstance(data, list):
                return len([v for v in data if str(v).strip()])
        except ValueError:
            pass
    return len([p for p in re.split(r"[;|,\s]+", s) if p])


def tidy_address(text):
    s = str(text).lower().replace("#", " unit ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    words = [ABBREV.get(w, w) for w in s.split()]
    return " ".join(w for w in words if w)


def median(values):
    v = sorted(values)
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def map_headers(headers, mapping):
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


def read_rows(path):
    """Return (rows as list of dicts, headers). Raises ValueError on an unreadable file."""
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("listings", data.get("items", []))
        if not isinstance(data, list):
            raise ValueError("expected a list of listings")
        rows, headers = [], []
        for item in data:
            if not isinstance(item, dict):
                raise ValueError("a listing is not an object")
            for k in item:
                if k not in headers:
                    headers.append(k)
            rows.append({k: (v if isinstance(v, list) else (None if v is None else str(v))) for k, v in item.items()})
        return rows, headers
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    return rows, headers


def load_ref(name):
    try:
        return json.loads((REF / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="a CSV or JSON file of listings")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--group-by", action="append", default=[], metavar="COLUMN",
                   help="compare price per area only within listings that share this column (repeatable); type is always used")
    p.add_argument("--comps", help="CSV or JSON of extra comparable listings: used for the band, not checked themselves")
    p.add_argument("--band", help="percent either side of the comparables' median price per area (default from references/ranges.json)")
    p.add_argument("--min-comps", type=int, help="fewest comparables needed for the band (default from references/ranges.json)")
    p.add_argument("--unit", choices=["sqft", "sqm"], help="unit of the size column (default sqft, or sqm when the header says so)")
    p.add_argument("--price-min")
    p.add_argument("--price-max")
    p.add_argument("--size-min")
    p.add_argument("--size-max")
    p.add_argument("--types", help="JSON file of allowed property types, in the format of references/property-types.json")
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

    req_ref = load_ref("required-fields.json")
    rng = load_ref("ranges.json")
    required = req_ref.get("fields", {}).get("value") or list(ALIASES)[1:]
    min_photos = int(req_ref.get("min_photos", {}).get("value", 1))
    exempt = {k.lower(): set(v) for k, v in req_ref.get("not_required_for", {}).get("value", {}).items()}
    types_file = pathlib.Path(args.types) if args.types else REF / "property-types.json"
    try:
        tdata = json.loads(types_file.read_text(encoding="utf-8"))
        tval = tdata.get("types", tdata) if isinstance(tdata, dict) else tdata
        tval = tval.get("value", tval) if isinstance(tval, dict) else tval
        allowed_types = {str(t).strip().lower() for t in tval}
        if not allowed_types:
            raise ValueError("empty list")
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        print(f"blocked: cannot read the types file {types_file}: {exc}")
        return 2

    try:
        band = Decimal(args.band if args.band else str(rng.get("band_percent", {}).get("value", "30")))
        if band <= 0:
            raise InvalidOperation
    except InvalidOperation:
        print(f"blocked: --band {args.band!r} is not a positive percent")
        return 2
    min_comps = args.min_comps if args.min_comps is not None else int(rng.get("min_comps", {}).get("value", 3))
    if min_comps < 1:
        print("blocked: --min-comps must be at least 1")
        return 2

    try:
        rows, headers = read_rows(src)
    except (OSError, UnicodeDecodeError, csv.Error, ValueError) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    cols = map_headers(headers, mapping)
    if not rows:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no listings found in {src}")
        return 2
    if "address" not in cols and "price" not in cols:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print("blocked: no address or price column found; name them with --map address=<header> --map price=<header>")
        return 2
    for g in args.group_by:
        if g not in headers and norm(g) not in {norm(h) for h in headers}:
            print(f"columns seen: {', '.join(headers)}")
            print(f"blocked: --group-by column {g!r} is not in the file")
            return 2
    group_cols = [next(h for h in headers if h == g or norm(h) == norm(g)) for g in args.group_by]

    unit = args.unit
    if not unit:
        unit = "sqm" if "size" in cols and re.search(r"sqm|m2|square_met", norm(cols["size"])) else "sqft"
    size_ref = rng.get(f"size_{unit}", {}).get("value", {})
    try:
        pmin = Decimal(args.price_min or rng.get("price", {}).get("value", {}).get("min", "1000"))
        pmax = Decimal(args.price_max or rng.get("price", {}).get("value", {}).get("max", "500000000"))
        smin = Decimal(args.size_min or size_ref.get("min", "100" if unit == "sqft" else "10"))
        smax = Decimal(args.size_max or size_ref.get("max", "200000" if unit == "sqft" else "20000"))
    except InvalidOperation:
        print("blocked: a --price-min/--price-max/--size-min/--size-max value is not a number")
        return 2
    bmax = int(rng.get("beds", {}).get("value", {}).get("max", 20))
    tmax = Decimal(str(rng.get("baths", {}).get("value", {}).get("max", 20)))

    print(f"listing check: {len(rows)} listings from {src}")
    print(f"ranges: price {pmin} to {pmax}; size {smin} to {smax} {unit}; beds 0 to {bmax}; baths 0 to {tmax} in steps of 0.5")
    print(f"band: price per {unit} within {band}% of the median of at least {min_comps} comparables, "
          f"grouped by type{''.join(' + ' + g for g in group_cols)}")
    unused = [h for h in headers if norm(h) in AREA_HINTS and h not in group_cols]
    fails, unverified, warns, fine = [], [], [], []
    for h in unused:
        distinct = {(r.get(h) or "").strip().lower() for r in rows if (r.get(h) or "").strip()}
        if len(distinct) > 1:
            warns.append(f"column '{h}' has {len(distinct)} different values but is not in --group-by; "
                         f"listings from different {h} values are compared with each other")
    if not set(ALIASES) - {"id"} <= set(cols):
        print(f"columns seen: {', '.join(headers)}")
    for field in required:
        if field not in cols:
            fails.append(f"no column for '{field}', so no listing has one (if it has another name, use --map {field}=<header>)")

    def get(row, c, cmap=cols):
        if c not in cmap:
            return None
        v = row.get(cmap[c])
        if isinstance(v, list):
            return v
        return None if v is None else str(v).strip()

    listings = []
    seen_ids = {}
    for i, row in enumerate(rows, 2 if src.suffix.lower() != ".json" else 1):
        lid = get(row, "id") or f"row {i}"
        seen_ids.setdefault(lid, []).append(i)
        listings.append({"id": lid, "row": row, "bad": [], "nv": []})

    for lid, where in seen_ids.items():
        if len(where) > 1:
            fails.append(f"{lid}: listing id used {len(where)} times")

    for L in listings:
        row, bad, nv = L["row"], L["bad"], L["nv"]
        ptype = (get(row, "type") or "").lower()
        skip = exempt.get(ptype, set())
        vals = {}
        for field in required:
            if field not in cols or field in skip:
                continue
            raw = get(row, field)
            if field == "photos":
                n = photo_count(raw)
                if n < min_photos:
                    bad.append(f"{n} photos, at least {min_photos} needed")
                continue
            if raw is None or raw == "" or raw == []:
                bad.append(f"missing {field}")
                continue
            if field in ("price", "size", "beds", "baths"):
                try:
                    vals[field] = number(raw)
                except ValueError:
                    nv.append(f"unreadable {field} {raw!r}")
        for field in [f for f in ("price", "size", "beds", "baths") if f not in required and f in cols and f not in skip]:
            try:
                v = number(get(row, field))
                if v is not None:
                    vals[field] = v
            except ValueError:
                nv.append(f"unreadable {field} {get(row, field)!r}")
        if ptype and ptype not in allowed_types:
            bad.append(f"type '{get(row, 'type')}' is not in the allowed list ({types_file.name})")
        price, size = vals.get("price"), vals.get("size")
        if price is not None and not (pmin <= price <= pmax):
            bad.append(f"price {price} is outside {pmin} to {pmax}")
        if size is not None and not (smin <= size <= smax):
            bad.append(f"size {size} {unit} is outside {smin} to {smax}")
        beds = vals.get("beds")
        if beds is not None and (beds != beds.to_integral_value() or not (0 <= beds <= bmax)):
            bad.append(f"beds {beds} is not a whole number from 0 to {bmax}")
        baths = vals.get("baths")
        if baths is not None and ((baths * 2) != (baths * 2).to_integral_value() or not (0 <= baths <= tmax)):
            bad.append(f"baths {baths} is not a step of 0.5 from 0 to {tmax}")
        L["ppa"] = None
        if price is not None and size is not None and pmin <= price <= pmax and smin <= size <= smax:
            L["ppa"] = price / size
        L["key"] = (ptype,) + tuple((row.get(g) or "").strip().lower() for g in group_cols)
        addr = get(row, "address")
        L["addr"] = tidy_address(addr) if addr else ""
        L["addr_raw"] = addr

    # comparables from --comps
    extra = []
    if args.comps:
        cpath = pathlib.Path(args.comps)
        try:
            crows, cheads = read_rows(cpath)
        except (OSError, UnicodeDecodeError, csv.Error, ValueError) as exc:
            print(f"blocked: cannot read the comps file {cpath}: {exc}")
            return 2
        ccols = map_headers(cheads, mapping)
        if not {"price", "size", "type"} <= set(ccols):
            print(f"blocked: the comps file needs price, size and type columns; columns seen: {', '.join(cheads)}")
            return 2
        for r in crows:
            try:
                cp, cs = number(get(r, "price", ccols)), number(get(r, "size", ccols))
            except ValueError:
                continue
            if cp is None or cs is None or not (smin <= cs <= smax) or not (pmin <= cp <= pmax):
                continue
            key = ((get(r, "type", ccols) or "").lower(),) + tuple((r.get(g) or "").strip().lower() for g in group_cols)
            extra.append((key, cp / cs))
        print(f"comparables file: {len(extra)} usable of {len(crows)} in {cpath}")

    # band
    band_checked = 0
    for L in listings:
        if L["ppa"] is None:
            continue
        others = [o["ppa"] for o in listings if o is not L and o["ppa"] is not None and o["key"] == L["key"]]
        others += [v for k, v in extra if k == L["key"]]
        if len(others) < min_comps:
            L["nv"].append(f"price per {unit} not compared: {len(others)} comparable(s) in its group, {min_comps} needed")
            continue
        med = median(others)
        if med <= 0:
            L["nv"].append(f"price per {unit} not compared: the median of its {len(others)} comparables is {med}")
            continue
        dev =(L["ppa"] - med) / med * 100
        band_checked += 1
        if abs(dev) > band:
            L["bad"].append(f"price per {unit} {L['ppa']:.2f} is {dev:+.0f}% from the median {med:.2f} of "
                            f"{len(others)} comparables (band {band}%)")

    # duplicate addresses
    by_addr = {}
    for L in listings:
        if L["addr"]:
            by_addr.setdefault(L["addr"], []).append(L)
    dup_ids = set()
    for addr, group in by_addr.items():
        if len(group) > 1:
            dup_ids.update(id(g) for g in group)
            fails.append(f"duplicate address: {', '.join(g['id'] for g in group)} "
                         f"({' / '.join(repr(g['addr_raw']) for g in group)})")
    if not any(len(g) > 1 for g in by_addr.values()) and "address" in cols:
        fine.append(f"addresses: {len(by_addr)} distinct, no duplicates")

    clean = 0
    for L in listings:
        for b in L["bad"]:
            fails.append(f"{L['id']}: {b}")
        for n in L["nv"]:
            unverified.append(f"{L['id']}: {n}")
        if not L["bad"] and not L["nv"] and id(L) not in dup_ids:
            clean += 1
    if band_checked:
        fine.append(f"price per {unit} compared for {band_checked} listing(s)")

    print(f"checked and fine: {clean} of {len(listings)} listings")
    for x in fine:
        print(f"  ok   {x}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    print("note: ranges, types and the band come from dated defaults in references/ (unverified) or your options; "
          "this is a data check, not a valuation")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those listings are not a pass")
        return 2
    print(f"RESULT pass: {len(listings)} listings, fields, ranges, price per area and addresses check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
