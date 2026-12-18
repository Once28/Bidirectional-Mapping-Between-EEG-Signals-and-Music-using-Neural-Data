#!/usr/bin/env python3
"""Check the identifiers in a catalog metadata file: ISBN-10 and ISBN-13 check digits, ISRC structure,
ISSN check digits, duplicates, and identifiers reused across different titles. Read-only.

  metadata_id_check.py catalog.csv                      CSV or TSV, one row per product, track or serial
  metadata_id_check.py catalog.json                     a JSON list of objects with the same fields
  metadata_id_check.py catalog.csv --map isbn="Product ID" --map title="Work"
  metadata_id_check.py tracks.csv --allow-repeats       one row per territory or price: repeats are not duplicates

Columns are found by name: any header containing "isbn", "isrc" or "issn" is checked as that identifier
(print_isbn, ebook_isbn, isbn_13, e_issn ...). Title, format and release columns are found by common names.
--map TYPE=HEADER (repeatable) adds a column the script missed. Types: isbn isrc issn title format release.

What it checks:
  ISBN     10 or 13 characters after removing hyphens, spaces and an "ISBN" label; ISBN-13 starts 978 or
           979 (9790 is ISMN and 977 is an ISSN barcode, neither is an ISBN) and its check digit is right;
           ISBN-10 check digit (mod 11, X only last); an isbn10 and isbn13 column on one row are the same book
  ISRC     12 characters: 2 letters, 3 letters or digits, 2-digit year, 5-digit designation (no check digit)
  ISSN     8 characters NNNN-NNNC with the right check digit (X for 10)
  repeats  an ISBN, ISRC or ISSN on two different titles fails; one ISBN on two formats of a title fails;
           the same ISBN or ISRC on the same title (and format or release) listed twice is a duplicate and
           fails unless --allow-repeats; an ISSN repeated on its own title (issues) and an ISRC on several
           releases of one title are normal and listed for information
  mangled  values a spreadsheet turned into numbers (9.78E+12, 9780306406157.0) are not verified;
           9-digit ISBNs and 7-digit ISSNs fail with a note that a leading zero may have been dropped

A right check digit does not prove an identifier was assigned or belongs to this publisher: registration
ranges, hyphen placement and agency records are not checked. The rules are in references/id-rules.json,
written from ISO 2108, ISO 3901 and ISO 3297 as remembered and marked unverified.

Exit codes: 0 = pass, 1 = fail (a bad check digit or structure, a reuse, a duplicate, a 10/13 mismatch),
            2 = not verified (mangled values, identifiers without a title, nothing to check)
                or blocked (no file, unreadable, no identifier column). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "id-rules.json"

TYPES = ("isbn", "isrc", "issn")
ALIASES = {
    "title": ["title", "book_title", "track_title", "work_title", "product_title", "journal_title", "serial_title",
              "track", "track_name", "name"],
    "format": ["format", "binding", "product_form", "edition_format", "medium"],
    "release": ["release", "release_title", "album", "release_id", "upc"],
}
DEFAULT_PREFIXES = ["978", "979"]
DEFAULT_NOT_ISBN = {"9790": "ISMN range (printed music), not an ISBN", "977": "ISSN barcode, not an ISBN"}
DEFAULT_ISRC = r"^[A-Z]{2}[A-Z0-9]{3}[0-9]{2}[0-9]{5}$"
MANGLED = re.compile(r"^\d(\.\d+)?[eE][+]?\d+$|^\d+\.0+$")
LABEL = re.compile(r"^\s*(isbn|issn|isrc|e-?issn|p-?issn)(-1[03])?\s*[:#]?\s*", re.I)


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def title_key(text):
    return " ".join(re.sub(r"[^\w]+", " ", (text or "").casefold()).split())


def load_rules():
    rules = {"prefixes": DEFAULT_PREFIXES, "not_isbn": DEFAULT_NOT_ISBN, "isrc": DEFAULT_ISRC}
    try:
        data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
        rules["prefixes"] = data["isbn13_prefixes"]["value"]
        rules["not_isbn"] = data["not_isbn_prefixes"]["value"]
        rules["isrc"] = data["isrc_pattern"]["value"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return rules


def clean(raw):
    s = LABEL.sub("", raw.strip())
    return re.sub(r"[\s\-‐-―.]+", "", s).upper()


def isbn13_check(first12):
    total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(first12))
    return str((10 - total % 10) % 10)


def isbn10_check(first9):
    total = sum(int(c) * (10 - i) for i, c in enumerate(first9))
    v = (11 - total % 11) % 11
    return "X" if v == 10 else str(v)


def issn_check(first7):
    total = sum(int(c) * (8 - i) for i, c in enumerate(first7))
    v = (11 - total % 11) % 11
    return "X" if v == 10 else str(v)


def check_isbn(v, rules):
    """Return (problem or None, canonical ISBN-13 or None, kind)."""
    if not re.fullmatch(r"[0-9X]+", v):
        return "has characters other than digits and a final X", None, None
    if len(v) == 13:
        if "X" in v:
            return "an ISBN-13 has digits only", None, None
        for pre, what in sorted(rules["not_isbn"].items(), key=lambda t: -len(t[0])):
            if v.startswith(pre):
                return f"starts {pre}: {what}", None, None
        if v[:3] not in rules["prefixes"]:
            return f"starts {v[:3]}, but an ISBN-13 starts {' or '.join(rules['prefixes'])}", None, None
        want = isbn13_check(v[:12])
        if v[12] != want:
            return f"check digit is {v[12]}, expected {want}", None, None
        return None, v, "13"
    if len(v) == 10:
        if "X" in v[:9]:
            return "X is only allowed as the last character of an ISBN-10", None, None
        want = isbn10_check(v[:9])
        if v[9] != want:
            return f"check digit is {v[9]}, expected {want}", None, None
        return None, "978" + v[:9] + isbn13_check("978" + v[:9]), "10"
    if len(v) == 9 and v.isdigit():
        hint = ""
        if isbn10_check(("0" + v)[:9]) == ("0" + v)[9]:
            hint = f" (0{v} would be a valid ISBN-10)"
        return f"9 digits: a spreadsheet may have dropped a leading zero{hint}", None, None
    return f"{len(v)} characters; an ISBN has 10 or 13", None, None


def check_isrc(v, rules):
    if re.fullmatch(rules["isrc"], v):
        return None, v
    if len(v) != 12:
        return f"{len(v)} characters; an ISRC has 12 (CC-XXX-YY-NNNNN)", None
    parts = []
    if not re.fullmatch(r"[A-Z]{2}", v[:2]):
        parts.append(f"prefix {v[:2]!r} is not 2 letters")
    if not re.fullmatch(r"[A-Z0-9]{3}", v[2:5]):
        parts.append(f"registrant {v[2:5]!r} is not 3 letters or digits")
    if not re.fullmatch(r"[0-9]{2}", v[5:7]):
        parts.append(f"year {v[5:7]!r} is not 2 digits")
    if not re.fullmatch(r"[0-9]{5}", v[7:]):
        parts.append(f"designation {v[7:]!r} is not 5 digits")
    return "; ".join(parts) or "does not match the ISRC pattern", None


def check_issn(v):
    if len(v) == 7 and re.fullmatch(r"[0-9]{6}[0-9X]", v):
        hint = f" (0{v[:3]}-{v[3:]} would be a valid ISSN)" if issn_check(("0" + v)[:7]) == ("0" + v)[7] else ""
        return f"7 characters: a spreadsheet may have dropped a leading zero{hint}", None
    if len(v) == 13 and v.startswith("977") and v.isdigit():
        return f"13 digits: this is an ISSN barcode; the ISSN inside it is {v[3:7]}-{v[7:10]}{issn_check(v[3:10])}", None
    if len(v) != 8 or not re.fullmatch(r"[0-9]{7}[0-9X]", v):
        return f"{v!r} is not 8 characters NNNN-NNNC", None
    want = issn_check(v[:7])
    if v[7] != want:
        return f"check digit is {v[7]}, expected {want}", None
    return None, v


def show(t, canon):
    if t == "issn":
        return f"{canon[:4]}-{canon[4:]}"
    return canon


def read_rows(src):
    """Return (rows as list of dicts, headers). Raises ValueError with a message when unreadable."""
    if src.suffix.lower() == ".json":
        data = json.loads(src.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = next((v for v in data.values() if isinstance(v, list)), None)
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise ValueError("the JSON is not a list of objects")
        headers = []
        for r in data:
            headers += [k for k in r if k not in headers]
        return [{k: ("" if v is None else str(v)) for k, v in r.items()} for r in data], headers
    text = src.read_text(encoding="utf-8-sig")
    delim = "\t" if src.suffix.lower() == ".tsv" or (text.split("\n", 1)[0].count("\t") > text.split("\n", 1)[0].count(",")) else ","
    reader = csv.DictReader(text.splitlines(), delimiter=delim)
    rows = list(reader)
    return rows, reader.fieldnames or []


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="a CSV, TSV or JSON catalog file")
    p.add_argument("--map", action="append", default=[], metavar="TYPE=HEADER",
                   help="name a column: isbn, isrc, issn (adds a column), title, format or release (repeatable)")
    p.add_argument("--allow-repeats", action="store_true",
                   help="the same identifier on the same title (and format or release) is information, not a duplicate")
    p.add_argument("--max-list", type=int, default=50, help="most lines printed per kind (default 50)")
    args = p.parse_args()

    src = pathlib.Path(args.source)
    if not src.is_file():
        print(f"blocked: {src} does not exist or is not a file")
        return 2
    try:
        rows, headers = read_rows(src)
    except (OSError, UnicodeDecodeError, ValueError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    if not rows:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no rows in {src}")
        return 2

    normed = {norm(h): h for h in headers}
    id_cols = {t: [] for t in TYPES}
    roles = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not TYPE=HEADER")
            return 2
        k, v = (x.strip() for x in m.split("=", 1))
        if k not in TYPES and k not in ALIASES:
            print(f"blocked: --map {k!r} is not one of: {', '.join(TYPES + tuple(ALIASES))}")
            return 2
        actual = v if v in headers else normed.get(norm(v))
        if actual is None:
            print(f"columns seen: {', '.join(headers)}")
            print(f"blocked: --map {k}={v!r}: no such column")
            return 2
        if k in TYPES:
            id_cols[k].append(actual)
        else:
            roles[k] = actual
    for h in headers:
        n = norm(h)
        for t in TYPES:
            if t in n and h not in id_cols[t] and not any(h in c for c in id_cols.values()):
                id_cols[t].append(h)
    used = {h for c in id_cols.values() for h in c}
    for role, names in ALIASES.items():
        if role in roles:
            continue
        for n in names:
            if n in normed and normed[n] not in used:
                roles[role] = normed[n]
                break
    if not any(id_cols.values()):
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print("blocked: no ISBN, ISRC or ISSN column found; name one with --map isbn=<header>")
        return 2

    rules = load_rules()
    tcol, fcol, rcol = roles.get("title"), roles.get("format"), roles.get("release")
    print(f"metadata id check: {len(rows)} rows from {src}")
    print("columns: " + "; ".join(f"{t.upper()} {', '.join(c)}" for t, c in id_cols.items() if c)
          + f"; title {tcol or '(none)'}" + (f"; format {fcol}" if fcol else "") + (f"; release {rcol}" if rcol else ""))

    fails, unverified, warns, info = [], [], [], []
    counts = {t: [0, 0] for t in TYPES}  # values seen, valid
    occ = {t: {} for t in TYPES}         # canonical -> list of (row, column, title_key, title, context)
    no_title_rows, no_id_rows = [], []

    isbn_cols = id_cols["isbn"]
    c10 = [c for c in isbn_cols if "10" in norm(c)]
    c13 = [c for c in isbn_cols if "13" in norm(c)]
    pair = (c10[0], c13[0]) if len(c10) == 1 and len(c13) == 1 else None
    multi_isbn = len([c for c in isbn_cols if not pair or c not in pair]) + (1 if pair else 0) > 1

    for i, row in enumerate(rows, 2 if src.suffix.lower() != ".json" else 1):
        where = f"row {i}" if src.suffix.lower() != ".json" else f"item {i}"
        title = (row.get(tcol) or "").strip() if tcol else ""
        tkey = title_key(title)
        had_id = False
        row_isbn = {}
        for t in TYPES:
            for col in id_cols[t]:
                raw = (row.get(col) or "").strip()
                if not raw:
                    continue
                had_id = True
                counts[t][0] += 1
                if MANGLED.match(raw):
                    unverified.append(f"{where} {col} {raw!r}: looks like a spreadsheet turned it into a number; "
                                      "export the column as text and run again")
                    continue
                v = clean(raw)
                if t == "isbn":
                    prob, canon, kind = check_isbn(v, rules)
                elif t == "isrc":
                    prob, canon = check_isrc(v, rules)
                else:
                    prob, canon = check_issn(v)
                if prob:
                    fails.append(f"{where} {col} {raw}: {prob}" + (f" ({title})" if title else ""))
                    continue
                counts[t][1] += 1
                if t == "isbn":
                    row_isbn.setdefault(col, (canon, kind, raw))
                    if fcol:
                        ctx = (row.get(fcol) or "").strip().casefold()
                    elif multi_isbn:
                        ctx = "/".join(pair) if pair and col in pair else col
                    else:
                        ctx = ""
                elif t == "isrc":
                    ctx = (row.get(rcol) or "").strip().casefold() if rcol else ""
                else:
                    ctx = ""
                lst = occ[t].setdefault(canon, [])
                if not any(o[0] == where for o in lst):
                    lst.append((where, col, tkey, title, ctx))
        # isbn10 / isbn13 on one row
        if pair and pair[0] in row_isbn and pair[1] in row_isbn:
            (a, _, ra), (b, _, rb) = row_isbn[pair[0]], row_isbn[pair[1]]
            if b.startswith("979"):
                fails.append(f"{where}: {pair[1]} {rb} starts 979, which has no ISBN-10, but {pair[0]} says {ra}")
            elif a != b:
                fails.append(f"{where}: {pair[0]} {ra} is ISBN-13 {a}, but {pair[1]} says {rb}; they are not the same book")
        seen_in_row = {}
        for col, (canon, _, raw) in row_isbn.items():
            if pair and col in pair:
                col = "/".join(pair)
            if canon in seen_in_row and seen_in_row[canon] != col:
                fails.append(f"{where}: the same ISBN {canon} is in {seen_in_row[canon]} and {col}; each format needs its own ISBN")
            seen_in_row.setdefault(canon, col)
        if had_id and tcol and not tkey:
            no_title_rows.append(where)
        if not had_id:
            no_id_rows.append(where)

    total_values = sum(c[0] for c in counts.values())
    if total_values == 0:
        print(f"checked: 0 identifiers; the identifier columns are empty in all {len(rows)} rows")
        print("RESULT not verified: no identifiers to check")
        return 2

    # repeats
    name = {"isbn": "ISBN", "isrc": "ISRC", "issn": "ISSN"}
    for t in TYPES:
        for canon, lst in occ[t].items():
            if len(lst) < 2:
                continue
            label = f"{name[t]} {show(t, canon)}"
            titled = [o for o in lst if o[2]]
            titles = {}
            for o in titled:
                titles.setdefault(o[2], []).append(o)
            if len(titles) > 1:
                parts = [f"'{v[0][3]}' ({', '.join(o[0] for o in v)})" for v in titles.values()]
                fails.append(f"{label}: reused across {len(titles)} different titles: {'; '.join(parts)}")
                continue
            if not tcol:
                unverified.append(f"{label}: on {len(lst)} rows ({', '.join(o[0] for o in lst)}), "
                                  "but there is no title column, so reuse across titles is not checked")
            if t == "issn":
                info.append(f"{label}: on {len(lst)} rows of one title ({', '.join(o[0] for o in lst)}), as issues of a serial")
                continue
            ctxs = {}
            for o in lst:
                ctxs.setdefault(o[4], []).append(o)
            if t == "isbn" and len([c for c in ctxs if c]) > 1:
                parts = [f"{c} ({', '.join(o[0] for o in v)})" for c, v in ctxs.items()]
                fails.append(f"{label}: one ISBN on {len(ctxs)} formats of '{lst[0][3] or '(no title)'}': "
                             f"{'; '.join(parts)}; each format needs its own ISBN")
                continue
            if t == "isrc" and len(ctxs) > 1 and all(ctxs):
                info.append(f"{label}: '{lst[0][3] or '(no title)'}' on {len(ctxs)} releases "
                            f"({', '.join(o[0] for o in lst)}), one recording on several releases")
                dup = [v for v in ctxs.values() if len(v) > 1]
                if not dup:
                    continue
                lst = max(dup, key=len)
            msg = f"{label}: listed {len(lst)} times for '{lst[0][3] or '(no title)'}' ({', '.join(o[0] for o in lst)})"
            if args.allow_repeats:
                info.append(msg + ", allowed by --allow-repeats")
            else:
                fails.append(msg + ": a duplicate (use --allow-repeats if the catalog has one row per territory or price)")

    if no_title_rows:
        unverified.append(f"{len(no_title_rows)} row(s) with an identifier but no title, so reuse across titles is "
                          f"not checked for them: {', '.join(no_title_rows[:20])}" + (" ..." if len(no_title_rows) > 20 else ""))
    if not tcol:
        warns.append("no title column found (name it with --map title=<header>); reuse across titles is checked only where an identifier repeats")
    if no_id_rows:
        info.append(f"{len(no_id_rows)} row(s) have no identifier at all: {', '.join(no_id_rows[:20])}"
                    + (" ..." if len(no_id_rows) > 20 else ""))

    print("checked: " + ", ".join(f"{c[0]} {name[t]} value(s), {c[1]} valid" for t, c in counts.items() if id_cols[t]))
    for t in TYPES:
        if id_cols[t]:
            n = len(occ[t])
            print(f"  ok   {name[t]}: {n} distinct valid identifier(s)")
    for tag, items in (("FAIL", fails), ("NOT VERIFIED", unverified), ("WARN", warns), ("INFO", info)):
        for x in items[:args.max_list]:
            print(f"{tag} {x}")
        if len(items) > args.max_list:
            print(f"{tag} ... and {len(items) - args.max_list} more (raise --max-list to see them)")
    print("note: check digits and structure only; a valid identifier may still be unassigned or another publisher's. "
          "Registration ranges, hyphen placement and agency records are not checked. "
          "Rules in references/id-rules.json are unverified (checked 2026-12-10).")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those rows are not a pass")
        return 2
    print(f"RESULT pass: {total_values} identifier value(s) in {len(rows)} rows, check digits, structure and repeats check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
