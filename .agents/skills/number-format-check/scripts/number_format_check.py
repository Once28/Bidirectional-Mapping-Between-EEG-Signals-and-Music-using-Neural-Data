#!/usr/bin/env python3
"""Check that the phone numbers in a dataset are E.164, show local formats normalised, and list duplicates. Read-only.

  number_format_check.py contacts.csv                        finds the phone column by name
  number_format_check.py contacts.csv --column mobile --column landline
  number_format_check.py contacts.csv --default-country GB   reads local formats (020 7946 0018) as GB numbers
  number_format_check.py numbers.txt                         one number per line
  number_format_check.py contacts.csv --default-country GB --out contacts-e164.csv

What it checks, per value:
  characters   digits, one leading +, and the separators space - . ( ) / only; letters and extensions fail
  plus form    +, then a country code that does not start with 0, at most max_digits digits in all
  country      the longest country code in the reference file that the number starts with
  length       the digits after the country code fit that country's nsn_min..nsn_max
  local form   with --default-country: the international prefix (00, 011) or the trunk digit (0) is read
               and the number rewritten as +<code><number>; without it, a local number is not verified
  duplicates   numbers that are the same once normalised, with every row they appear on
Values already E.164 pass. Values that normalise (spaces in a + number, or a local form read with
--default-country) are listed with their E.164 form as WARN and still pass, unless --strict.

The reference file (references/country-codes.json, or your own with --countries) is a small example set
written from memory and marked unverified; a country code it does not list is not verified, not failed.
It checks format and length only. It does not say a number is assigned, reachable or owned by the contact.

Options:
  --column NAME        a column to check (repeatable); default: the first of phone, phone_number, mobile,
                       msisdn, tel, telephone, e164, number
  --id NAME            a column to name rows by in the report (default: the row number)
  --default-country CC two-letter code from the reference file, used to read local formats
  --countries FILE     your own reference file in the same format
  --strict             values that need normalising fail instead of warning
  --allow-duplicates   duplicates are listed as WARN instead of failing (shared lines, households)
  --allow-empty        empty cells are counted as INFO instead of failing
  --out FILE           write a NEW csv: the input plus <column>_e164 and <column>_status; refuses to overwrite

Exit codes: 0 = pass, 1 = fail (bad characters, extension, wrong length, too many digits, a local number
            that does not fit, an empty cell, a duplicate), 2 = not verified (a local number with no
            --default-country, a country code not in the reference) or blocked (no file, no phone column,
            an unknown --default-country, a bad reference file, --out exists). The last line is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT_REF = HERE.parent / "references" / "country-codes.json"
COLUMN_NAMES = ["phone", "phone_number", "mobile", "msisdn", "tel", "telephone", "e164", "number"]
SEPARATORS = " -.()/\t"
EXT = re.compile(r"(ext\.?|extension|x|#)\s*\d+\s*$", re.I)


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def blocked(msg):
    print(f"blocked: {msg}")
    return 2


def load_reference(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    countries = {}
    for cc, entry in (data.get("countries") or {}).items():
        v = entry.get("value", entry) if isinstance(entry, dict) else None
        if not isinstance(v, dict) or not str(v.get("code", "")).isdigit():
            raise ValueError(f"country {cc}: no numeric code")
        countries[cc.upper()] = {
            "code": str(v["code"]), "min": int(v["nsn_min"]), "max": int(v["nsn_max"]),
            "trunk": v.get("trunk_prefix") or "", "intl": v.get("international_prefix") or "",
            "verified": bool(entry.get("verified", False)),
        }
    if not countries:
        raise ValueError("no countries")
    md = data.get("max_digits", 15)
    max_digits = int(md.get("value", 15) if isinstance(md, dict) else md)
    return countries, max_digits, bool(data.get("verified", False))


def by_code(countries):
    codes = {}
    for cc, c in countries.items():
        codes.setdefault(c["code"], []).append(cc)
    return codes


def check_plus(digits, countries, codes, max_digits):
    """digits after the +. Returns (state, detail, e164)."""
    if digits.startswith("0"):
        return "fail", "a country code cannot start with 0", None
    if len(digits) > max_digits:
        return "fail", f"{len(digits)} digits after the +; E.164 allows at most {max_digits}", None
    for n in (3, 2, 1):
        code = digits[:n]
        if code in codes:
            nsn = digits[n:]
            names = codes[code]
            lo = min(countries[c]["min"] for c in names)
            hi = max(countries[c]["max"] for c in names)
            if not lo <= len(nsn) <= hi:
                span = f"{lo}" if lo == hi else f"{lo} to {hi}"
                return "fail", (f"+{code} ({', '.join(names)}) takes {span} digits after the country code, "
                                f"this has {len(nsn)}"), None
            return "ok", f"+{code} ({', '.join(names)})", "+" + digits
    return "nv", f"country code not in the reference file (starts +{digits[:3]})", None


def classify(raw, countries, codes, max_digits, home):
    """Returns (state, detail, e164) with state ok | reformat | local | fail | nv | empty."""
    s = (raw or "").strip()
    if not s:
        return "empty", "empty", None
    if EXT.search(s):
        return "fail", "has an extension; E.164 has no room for one, keep it in its own column", None
    body = s[1:] if s.startswith("+") else s
    bad = sorted({ch for ch in body if not ch.isdigit() and ch not in SEPARATORS})
    if bad:
        return "fail", f"characters other than digits and separators: {' '.join(bad)}", None
    digits = "".join(ch for ch in body if ch.isdigit())
    if not digits:
        return "fail", "no digits", None
    if s.startswith("+"):
        state, detail, e164 = check_plus(digits, countries, codes, max_digits)
        if state == "fail" and "(0)" in s.replace(" ", ""):
            detail += "; the (0) trunk digit is not part of E.164, drop it"
        if state == "ok" and s != e164:
            return "reformat", f"written with separators; {detail}", e164
        return state, detail, e164
    if home is None:
        return "nv", "no + and no --default-country, so the country is unknown", None
    c = countries[home]
    if c["intl"] and digits.startswith(c["intl"]):
        state, detail, e164 = check_plus(digits[len(c["intl"]):], countries, codes, max_digits)
        if state == "ok":
            return "local", f"international prefix {c['intl']} read as +; {detail}", e164
        return state, f"after the {c['intl']} prefix: {detail}", None
    nsn = digits
    how = f"read as a {home} number"
    if c["trunk"] and nsn.startswith(c["trunk"]) and len(nsn) - len(c["trunk"]) >= c["min"]:
        nsn = nsn[len(c["trunk"]):]
        how = f"trunk {c['trunk']} dropped, read as a {home} number"
    if not c["min"] <= len(nsn) <= c["max"]:
        span = f"{c['min']}" if c["min"] == c["max"] else f"{c['min']} to {c['max']}"
        return "fail", f"local number does not fit {home}: {len(nsn)} digits, {home} takes {span}", None
    e164 = "+" + c["code"] + nsn
    if len(e164) - 1 > max_digits:
        return "fail", f"{len(e164) - 1} digits once normalised; E.164 allows at most {max_digits}", None
    return "local", how, e164


def read_rows(path, columns, id_col):
    if path.suffix.lower() == ".txt":
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        return ["number"], [{"number": ln} for ln in lines if ln.strip()], ["number"], None, 1
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    normed = {norm(h): h for h in headers}
    chosen = []
    for c in columns:
        if c in headers:
            chosen.append(c)
        elif norm(c) in normed:
            chosen.append(normed[norm(c)])
        else:
            raise LookupError(f"column '{c}' not found")
    if not chosen:
        for n in COLUMN_NAMES:
            if n in normed:
                chosen = [normed[n]]
                break
    idc = None
    if id_col:
        idc = id_col if id_col in headers else normed.get(norm(id_col))
        if idc is None:
            raise LookupError(f"--id column '{id_col}' not found")
    return headers, rows, chosen, idc, 2


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("data", type=pathlib.Path, help="a .csv with a phone column, or a .txt with one number per line")
    ap.add_argument("--column", action="append", default=[])
    ap.add_argument("--id")
    ap.add_argument("--default-country")
    ap.add_argument("--countries", type=pathlib.Path, default=DEFAULT_REF)
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--allow-duplicates", action="store_true")
    ap.add_argument("--allow-empty", action="store_true")
    ap.add_argument("--out", type=pathlib.Path)
    args = ap.parse_args()

    if not args.data.is_file():
        return blocked(f"{args.data} does not exist or is not a file")
    try:
        countries, max_digits, ref_verified = load_reference(args.countries)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return blocked(f"reference file {args.countries} cannot be read ({exc})")
    codes = by_code(countries)
    home = None
    if args.default_country:
        home = args.default_country.strip().upper()
        if home not in countries:
            return blocked(f"--default-country {home} is not in {args.countries.name}; "
                           f"known: {' '.join(sorted(countries))}. Add it to your own --countries file")
    if args.out is not None:
        if args.out.exists():
            return blocked(f"--out {args.out} exists; pick a new file name (nothing is overwritten)")
        if args.out.resolve() == args.data.resolve():
            return blocked("--out is the input file; pick a new file name")
    try:
        headers, rows, cols, idc, first = read_rows(args.data, args.column, args.id)
    except LookupError as exc:
        return blocked(f"{exc}; columns seen: {', '.join(headers_of(args.data))}")
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return blocked(f"cannot read {args.data} ({exc})")
    if not cols:
        return blocked(f"no phone column found; columns seen: {', '.join(headers) or 'none'}. "
                       "Name it with --column")
    if not rows:
        return blocked(f"{args.data.name} has no rows")

    print(f"checked: {args.data.name}, column(s) {', '.join(cols)}, {len(rows)} row(s)")
    print(f"reference: {args.countries.name}, {len(countries)} countries, max {max_digits} digits"
          + ("" if ref_verified else " (example set, values unverified; check them against the ITU and national plans)"))
    print(f"default country: {home or 'none (local formats are not verified)'}"
          + (f" (+{countries[home]['code']}, trunk {countries[home]['trunk'] or 'none'}, "
             f"international prefix {countries[home]['intl'] or 'none'})" if home else ""))

    fails, nv, warns, info = [], [], [], []
    counts = {"ok": 0, "reformat": 0, "local": 0, "fail": 0, "nv": 0, "empty": 0}
    seen = {}
    results = []
    for i, row in enumerate(rows, first):
        out = {}
        for col in cols:
            raw = row.get(col) or ""
            tag = f"row {i}" + (f" ({row.get(idc)})" if idc else "") + (f" {col}" if len(cols) > 1 else "")
            state, detail, e164 = classify(raw, countries, codes, max_digits, home)
            counts[state] += 1
            out[col] = (state, e164)
            shown = f"'{raw.strip()}'"
            if state == "fail":
                fails.append(f"{tag} {shown}: {detail}")
            elif state == "nv":
                nv.append(f"{tag} {shown}: {detail}")
            elif state == "empty":
                (info if args.allow_empty else fails).append(f"{tag}: empty")
            elif state in ("reformat", "local"):
                line = f"{tag} {shown} -> {e164} ({detail})"
                (fails if args.strict else warns).append(line + (" [not E.164 as written]" if args.strict else ""))
            if e164:
                seen.setdefault(e164, []).append((tag, raw.strip()))
        results.append(out)

    dups = {k: v for k, v in seen.items() if len(v) > 1}
    for e164, where in sorted(dups.items()):
        line = f"duplicate {e164}: " + "; ".join(f"{t} '{r}'" for t, r in where)
        (warns if args.allow_duplicates else fails).append(line)

    total = sum(counts.values())
    print(f"E.164 as written: {counts['ok']}; normalisable: {counts['reformat'] + counts['local']} "
          f"({counts['reformat']} separators, {counts['local']} local); failed: {counts['fail']}; "
          f"not verified: {counts['nv']}; empty: {counts['empty']}; duplicates after normalising: {len(dups)}")
    for x in fails:
        print(f"FAIL {x}")
    for x in nv:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")

    if args.out is not None:
        extra = [h for c in cols for h in (f"{c}_e164", f"{c}_status")]
        with open(args.out, "x", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(headers) + extra, extrasaction="ignore")
            w.writeheader()
            for row, out in zip(rows, results):
                add = {}
                for c in cols:
                    st, e = out[c]
                    add[f"{c}_e164"] = e or ""
                    add[f"{c}_status"] = {"ok": "e164", "reformat": "normalised", "local": "normalised",
                                          "nv": "not verified"}.get(st, st)
                w.writerow(dict(row) | add)
        print(f"wrote {args.out} (a new file; the input was not changed)")
    print("note: format and length only; this does not show that a number is assigned or reachable")

    if fails:
        print(f"RESULT fail: {len(fails)} problem(s) in {total} value(s)"
              + (f", {len(nv)} not verified" if nv else ""))
        return 1
    if nv:
        print(f"RESULT not verified: {len(nv)} number(s) could not be checked; they are not a pass")
        return 2
    print(f"RESULT pass: {total - counts['empty']} number(s) are E.164 or normalise to it"
          + (f" ({counts['reformat'] + counts['local']} need normalising)" if counts['reformat'] + counts['local'] else ""))
    return 0


def headers_of(path):
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            return next(csv.reader(fh), [])
    except (OSError, UnicodeDecodeError, csv.Error):
        return []


if __name__ == "__main__":
    sys.exit(main())
