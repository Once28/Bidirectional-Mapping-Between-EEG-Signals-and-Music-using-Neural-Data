#!/usr/bin/env python3
"""Check vehicle identification numbers (VINs) for structure, check digit, model-year code and duplicates. Read-only.

  vin_check.py inventory.csv                         a CSV with a VIN column (found by name, or --column)
  vin_check.py vins.txt                              one VIN per line; blank lines and lines starting # skipped
  vin_check.py --vin 1M8GDM9AXKP042788 --vin ...     VINs given on the command line
  vin_check.py stock.csv --column "Chassis No" --year-column "MY" --market na
  vin_check.py stock.csv --out findings.csv          also write the findings to a NEW CSV (never overwrites)

What it checks, per VIN:
  length       17 characters
  characters   only A-Z and 0-9, and never I, O or Q (often typed for 1 and 0); positions are named
  check digit  position 9 against the weighted sum of the other 16 (remainder 10 is X). It is required in
               North America. --market auto (default) enforces it when the VIN starts 1-5 and only warns
               for other makers' regions; --market na enforces it for every VIN (US or Canadian stock);
               --market other never enforces it, mismatches are warnings
  model year   position 10 is a valid year code (not 0, I, O, Q, U or Z); with a model-year column, the
               code matches the stated year (codes repeat every 30 years)
  duplicates   the same VIN on more than one row (a failure; --allow-duplicates makes it a warning, for
               logs where one vehicle appears many times)
Not verified (never a pass): VINs with masked characters (*, ?, #, _), vehicles whose model-year column says
before 1981 (no common VIN standard), and model years that cannot be read.

The rule data (weights, letter values, year codes) is in ../references/vin-rules.json, written from memory
of 49 CFR Part 565 and ISO 3779 and marked unverified there. The script checks the format only: a VIN that
passes may still belong to no real vehicle, or to a different one. It does not decode the maker, prove
identity or title, or look anything up online. Not legal advice.

Exit codes: 0 = pass, 1 = fail (bad length, a forbidden or unknown character, a wrong check digit where it
            applies, an invalid or mismatched year code, an empty VIN, a duplicate),
            2 = not verified (masked, pre-1981, unreadable year) or blocked (no input, no VIN column,
                unreadable file, --out exists). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "vin-rules.json"
VIN_NAMES = ["vin", "vin_number", "vin_no", "vin_code", "vehicle_identification_number", "chassis_number",
             "chassis_no", "chassis", "frame_number"]
YEAR_NAMES = ["model_year", "year", "my", "vehicle_year", "modelyear"]
MASK = set("*?#_")


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def load_rules(path):
    data = json.loads(pathlib.Path(path).read_text())
    rules = {k: data[k]["value"] for k in ("length", "forbidden_characters", "transliteration", "weights",
                                          "check_digit_regions", "year_codes", "first_standard_year")}
    rules["first_year"] = data["year_codes"]["first_year"]
    unverified = sorted(k for k, v in data.items() if isinstance(v, dict) and v.get("verified") is False)
    return rules, unverified


def char_value(c, rules):
    if c.isdigit():
        return int(c)
    return rules["transliteration"].get(c)


def check_digit(vin, rules):
    total = 0
    for i, c in enumerate(vin):
        v = char_value(c, rules)
        if v is None:
            return None
        total += v * rules["weights"][i]
    r = total % 11
    return "X" if r == 10 else str(r)


def years_for(code, rules):
    codes = rules["year_codes"]
    i = codes.index(code)
    last = datetime.date.today().year + 2
    return [y for y in (rules["first_year"] + i + 30 * k for k in range(3)) if y <= last] or [rules["first_year"] + i]


def find_column(headers, wanted, names):
    normed = {norm(h): h for h in headers}
    if wanted:
        if wanted in headers:
            return wanted
        return normed.get(norm(wanted))
    for n in names:
        if n in normed:
            return normed[n]
    return None


def read_source(args):
    """Return (records, headers, error). Each record is (where, raw vin, raw year or None)."""
    if args.vin:
        return [(f"--vin {i + 1}", v, None) for i, v in enumerate(args.vin)], [], None
    src = pathlib.Path(args.source)
    if not src.exists():
        return None, [], f"{src} does not exist"
    if src.is_dir():
        return None, [], f"{src} is a folder; give a .csv or .txt file"
    try:
        text = src.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return None, [], f"cannot read {src}: {exc}"
    if src.suffix.lower() in (".txt", ".lst", ".list"):
        recs = []
        for n, line in enumerate(text.splitlines(), 1):
            s = line.strip()
            if s and not s.startswith("#"):
                recs.append((f"line {n}", s, None))
        return recs, [], None
    delim = "\t" if src.suffix.lower() == ".tsv" else ","
    reader = csv.reader(text.splitlines(), delimiter=delim)
    rows = list(reader)
    if not rows:
        return [], [], None
    headers = rows[0]
    vcol = find_column(headers, args.column, VIN_NAMES)
    if vcol is None:
        return None, headers, "no VIN column found; name it with --column <header>"
    ycol = find_column(headers, args.year_column, YEAR_NAMES)
    if args.year_column and ycol is None:
        return None, headers, f"--year-column {args.year_column!r} is not a column"
    vi = headers.index(vcol)
    yi = headers.index(ycol) if ycol else None
    recs = []
    for n, row in enumerate(rows[1:], 2):
        if not any(c.strip() for c in row):
            continue
        v = row[vi] if vi < len(row) else ""
        y = (row[yi] if yi < len(row) else "") if yi is not None else None
        recs.append((f"row {n}", v, y))
    args.found_columns = (vcol, ycol)
    return recs, headers, None


def check_one(where, raw, year_raw, rules, market):
    """Return (vin, fails, unverified, warns, info)."""
    fails, nv, warns, info = [], [], [], []
    vin = (raw or "").strip()
    if vin == "":
        return "", [f"{where}: empty VIN"], nv, warns, info
    if vin != vin.upper():
        warns.append(f"{where}: {vin} is not all capitals; checked as {vin.upper()}")
        vin = vin.upper()
    tag = f"{where} {vin}"
    year = None
    if year_raw is not None and year_raw.strip() != "":
        try:
            year = int(year_raw.strip())
        except ValueError:
            nv.append(f"{tag}: model year {year_raw.strip()!r} cannot be read, so the year code is not compared")
    if year is not None and year < rules["first_standard_year"]:
        nv.append(f"{tag}: model year {year} is before {rules['first_standard_year']}; no common VIN standard to check against")
        return vin, fails, nv, warns, info
    if any(c in MASK for c in vin):
        nv.append(f"{tag}: masked characters ({', '.join(sorted(set(c for c in vin if c in MASK)))}); not checked")
        return vin, fails, nv, warns, info
    n = rules["length"]
    if len(vin) != n:
        fails.append(f"{tag}: {len(vin)} characters, a VIN has {n}")
    bad_chars = False
    for i, c in enumerate(vin, 1):
        if c in rules["forbidden_characters"]:
            hint = {"I": "often a 1", "O": "often a 0", "Q": "often a 0"}.get(c, "")
            fails.append(f"{tag}: letter {c} at position {i} is not allowed in a VIN ({hint})")
            bad_chars = True
        elif not (c.isascii() and c.isalnum()):
            fails.append(f"{tag}: character {c!r} at position {i} is not allowed in a VIN")
            bad_chars = True
    if len(vin) != n or bad_chars:
        return vin, fails, nv, warns, info
    # check digit
    expect = check_digit(vin, rules)
    applies = market == "na" or (market == "auto" and vin[0] in rules["check_digit_regions"])
    if vin[8] != expect:
        msg = f"{tag}: check digit (position 9) is {vin[8]}, the computed one is {expect}"
        if applies:
            fails.append(msg + (" (--market na)" if market == "na" and vin[0] not in rules["check_digit_regions"] else ""))
        else:
            warns.append(msg + "; not required outside North America, required if this vehicle is sold in the US "
                               "or Canada (use --market na)")
    # model year
    code = vin[9]
    if code not in rules["year_codes"]:
        fails.append(f"{tag}: model year character {code} at position 10 is not a valid year code")
    elif year is not None:
        want = rules["year_codes"][(year - rules["first_year"]) % 30]
        if want != code:
            ys = " or ".join(str(y) for y in years_for(code, rules))
            fails.append(f"{tag}: model year column says {year} (code {want}), but position 10 is {code} ({ys})")
    return vin, fails, nv, warns, info


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", nargs="?", help="a .csv (or .tsv) with a VIN column, or a .txt with one VIN per line")
    p.add_argument("--vin", action="append", default=[], help="a VIN to check (repeatable); instead of a file")
    p.add_argument("--column", help="header of the VIN column, if it is not found by name")
    p.add_argument("--year-column", help="header of the model-year column, if it is not found by name")
    p.add_argument("--market", choices=["auto", "na", "other"], default="auto",
                   help="where the check digit is required: auto (VINs starting 1-5), na (all), other (none)")
    p.add_argument("--allow-duplicates", action="store_true", help="report repeated VINs as warnings, not failures")
    p.add_argument("--out", help="write the findings to this NEW CSV file; refuses to overwrite")
    p.add_argument("--rules", default=str(RULES_FILE), help="rule data JSON (default references/vin-rules.json)")
    args = p.parse_args()
    args.found_columns = (None, None)

    if args.source and args.vin:
        print("blocked: give a file or --vin values, not both")
        return 2
    if not args.source and not args.vin:
        print("blocked: no input; give a .csv or .txt of VINs, or --vin <VIN>")
        return 2
    if args.out and pathlib.Path(args.out).exists():
        print(f"blocked: --out {args.out} exists; this script never overwrites a file, pick a new name")
        return 2
    try:
        rules, unverified_rules = load_rules(args.rules)
    except (OSError, ValueError, KeyError) as exc:
        print(f"blocked: cannot read the rule data {args.rules}: {exc}")
        return 2

    recs, headers, err = read_source(args)
    if err:
        if headers:
            print(f"columns seen: {', '.join(headers)}")
        print(f"blocked: {err}")
        return 2
    if not recs:
        if headers:
            print(f"columns seen: {', '.join(headers)}")
        print(f"blocked: no VINs found in {args.source}")
        return 2

    vcol, ycol = args.found_columns
    print(f"vin check: {len(recs)} VINs from {args.source or 'the command line'}")
    if vcol:
        print(f"columns: VIN = {vcol!r}, model year = {ycol!r}" if ycol else f"columns: VIN = {vcol!r}, no model-year column")
    print(f"check digit enforced: {'every VIN' if args.market == 'na' else 'none (warnings only)' if args.market == 'other' else 'VINs starting 1-5 (North America); others warn'}")

    fails, unverified, warns, info = [], [], [], []
    seen = {}
    clean = 0
    for where, raw, year_raw in recs:
        vin, f, nv, w, i = check_one(where, raw, year_raw, rules, args.market)
        fails += f
        unverified += nv
        warns += w
        info += i
        if vin:
            seen.setdefault(vin, []).append(where)
        if not f and not nv:
            clean += 1
    dup_count = 0
    for vin, places in seen.items():
        if len(places) > 1:
            dup_count += 1
            msg = f"duplicate {vin}: on {', '.join(places)}"
            (warns if args.allow_duplicates else fails).append(msg)
    dup_rows = sum(len(p) for p in seen.values() if len(p) > 1)

    print(f"checked and fine (before duplicates): {clean} of {len(recs)} VINs")
    print(f"duplicates: {dup_count} VIN(s) on {dup_rows} rows" if dup_count else "duplicates: none")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    if unverified_rules:
        print(f"note: rule data not verified against the primary source: {', '.join(unverified_rules)} "
              f"(see references/vin-rules.json)")
    print("note: format check only; a passing VIN may belong to no vehicle or a different one")

    if args.out:
        out = pathlib.Path(args.out)
        try:
            with open(out, "x", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["state", "finding"])
                for state, items in (("FAIL", fails), ("NOT VERIFIED", unverified), ("WARN", warns)):
                    for x in items:
                        w.writerow([state, x])
        except FileExistsError:
            print(f"blocked: --out {out} exists; this script never overwrites a file, pick a new name")
            return 2
        print(f"findings written to {out} (new file)")

    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} VIN(s) could not be checked; they are not a pass")
        return 2
    print(f"RESULT pass: {len(recs)} VINs, structure, check digits, year codes and duplicates check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
