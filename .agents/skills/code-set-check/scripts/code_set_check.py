#!/usr/bin/env python3
"""Check that ICD-10-CM, ICD-10, SNOMED CT or LOINC codes in a dataset are well formed and exist in your code list. Read-only.

  code_set_check.py claims.csv --system icd10cm --codes icd10cm-2026.txt --version 2026
  code_set_check.py labs.csv --system loinc --column result_loinc --codes loinc.csv --version 2.80
  code_set_check.py problems.csv --system snomed --codes snomed-subset.json
  code_set_check.py claims.csv --system icd10cm                      format only; existence not verified
  code_set_check.py claims.csv --system icd10cm --codes list.txt --out findings.csv

What it checks, for every code in the chosen columns:
  format      the shape in references/code-formats.json (or --formats): ICD-10-CM and ICD-10 letter and digit
              pattern with an optional dot after the third character; SNOMED CT concept id digits, partition
              and Verhoeff check digit; LOINC number, hyphen and Mod 10 check digit
  exists      the code is in the --codes file; ICD codes match with or without the dot
  active      when the code list marks a code inactive (an "active" column or field set to 0/false/no)
  version     the code list states its system and version; both match --system and --version
A cell may hold several codes separated by | or ; and each one is checked. Blank cells are counted, not failed.
Lower-case ICD codes are matched in upper case and listed as a warning.

Code list file (--codes):
  .txt   one code per line; lines "# system: icd10cm" and "# version: 2026" state the list
  .csv   a column named code (or the first column); optional columns version, system, active;
         or "# system:" and "# version:" lines before the header
  .json  {"system": "icd10cm", "version": "2026", "codes": ["E11.9", {"value": "I10", "active": true}]}
references/example-code-list.json shows the format; it is a made-up subset, not an official release.

It checks codes against the list you give for the version you state. It does not say whether a code is the
right one for a patient or claim. Not clinical, coding or billing advice; a qualified coder signs off.

Exit codes: 0 = pass (every code well formed and in the list of the stated version),
            1 = fail (a malformed, unknown or inactive code),
            2 = not verified (no code list, a list that states no version, no codes in the columns)
                or blocked (no dataset, no code column, unknown system, list system or version differs
                from the one stated, unreadable list, an --out file that exists). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
FORMATS_FILE = HERE.parent / "references" / "code-formats.json"
FALSE_WORDS = {"0", "false", "no", "n", "inactive", "retired", "deprecated"}
SHOW = 20

# Verhoeff tables (dihedral group D5)
V_D = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
       [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
       [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
       [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
V_P = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
       [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
       [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]


def verhoeff_ok(digits):
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = V_D[c][V_P[i % 8][int(ch)]]
    return c == 0


def mod10_ok(number, check):
    """LOINC Mod 10: Luhn check digit computed over the number part."""
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return (10 - total % 10) % 10 == int(check)


def blocked(msg):
    print(f"blocked: {msg}")
    return 2


def load_formats(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    systems = data.get("systems")
    if not isinstance(systems, dict) or not systems:
        raise ValueError("no 'systems' object")
    return data, systems


def resolve_system(name, systems):
    key = re.sub(r"[\s_]", "", (name or "").lower())
    for sid, rule in systems.items():
        names = {sid} | {re.sub(r"[\s_]", "", a.lower()) for a in rule.get("aliases", [])}
        if key in names:
            return sid
    return None


def norm_key(code, system):
    code = code.strip().upper()
    if system.startswith("icd"):
        code = code.replace(".", "")
    return code


def check_format(raw, system, rule):
    """Return (problem or None, warning or None)."""
    code = raw.strip()
    warn = None
    if system.startswith("icd") and code != code.upper():
        warn = "lower case"
        code = code.upper()
    if not re.fullmatch(rule["value"], code):
        hint = ""
        if system.startswith("icd") and re.fullmatch(r"[0-9]{3,5}(\.[0-9]{1,2})?", code):
            hint = " (looks like an ICD-9 code)"
        return f"does not match the {system} pattern{hint}", warn
    if system.startswith("icd"):
        limit = rule.get("max_length", {}).get("value")
        if limit and len(code.replace(".", "")) > limit:
            return f"longer than {limit} characters", warn
    if rule.get("check") == "verhoeff":
        if not verhoeff_ok(code):
            return "Verhoeff check digit is wrong", warn
        parts = rule.get("partition", {}).get("value")
        if parts and code[-3:-1] not in parts:
            kind = {"1": "a description id", "2": "a relationship id"}.get(code[-2], "not a concept id")
            return f"partition {code[-3:-1]} is {kind}, not a concept id", warn
    if rule.get("check") == "mod10":
        number, check = code.split("-")
        if not mod10_ok(number, check):
            return "Mod 10 check digit is wrong", warn
    return None, warn


def read_comment_meta(lines):
    meta = {}
    for ln in lines:
        m = re.match(r"\s*#\s*(system|version)\s*[:=]\s*(.+?)\s*$", ln, re.I)
        if m:
            meta[m.group(1).lower()] = m.group(2)
    return meta


def load_code_list(path, system):
    """Return (codes dict key->active bool, list system, list version, entries read)."""
    p = pathlib.Path(path)
    text = p.read_text(encoding="utf-8-sig")
    codes, lsys, lver = {}, None, None
    suffix = p.suffix.lower()
    if suffix == ".json":
        data = json.loads(text)
        if isinstance(data, list):
            data = {"codes": data}
        lsys, lver = data.get("system"), data.get("version")
        for item in data.get("codes", []):
            if isinstance(item, dict):
                value = item.get("value") or item.get("code")
                active = str(item.get("active", True)).strip().lower() not in FALSE_WORDS
            else:
                value, active = item, True
            if value not in (None, ""):
                codes[norm_key(str(value), system)] = active
        return codes, lsys, lver
    lines = text.splitlines()
    meta = read_comment_meta(lines)
    lsys, lver = meta.get("system"), meta.get("version")
    body = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
    if suffix in (".csv", ".tsv"):
        delim = "\t" if suffix == ".tsv" else ","
        reader = csv.DictReader(body, delimiter=delim)
        heads = {h.strip().lower(): h for h in (reader.fieldnames or [])}
        col = next((heads[h] for h in ("code", "value", "concept_id", "loinc_num", "id") if h in heads),
                   (reader.fieldnames or [None])[0])
        versions, systems_seen = set(), set()
        for row in reader:
            value = (row.get(col) or "").strip()
            if not value:
                continue
            active = True
            if "active" in heads:
                active = (row.get(heads["active"]) or "1").strip().lower() not in FALSE_WORDS
            if "status" in heads:
                active = active and (row.get(heads["status"]) or "").strip().lower() not in FALSE_WORDS
            codes[norm_key(value, system)] = active
            if "version" in heads and (row.get(heads["version"]) or "").strip():
                versions.add(row[heads["version"]].strip())
            if "system" in heads and (row.get(heads["system"]) or "").strip():
                systems_seen.add(row[heads["system"]].strip())
        if len(versions) > 1:
            raise ValueError(f"the list holds more than one version: {', '.join(sorted(versions))}")
        if versions and not lver:
            lver = versions.pop()
        if len(systems_seen) == 1 and not lsys:
            lsys = systems_seen.pop()
        return codes, lsys, lver
    for ln in body:
        value = ln.strip().split()[0].split(",")[0]
        codes[norm_key(value, system)] = True
    return codes, lsys, lver


def version_matches(stated, listed):
    a, b = stated.strip().lower(), listed.strip().lower()
    # "2026" matches "FY2026" or "2026 release"; "2.8" does not match "2.80" and "2025" does not match "20251"
    return a == b or re.search(r"(?<![0-9.])" + re.escape(a) + r"(?![0-9.])", b) is not None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dataset", help="CSV or TSV file with the codes")
    ap.add_argument("--system", help="icd10cm, icd10, snomed or loinc (guessed from the column name when left out)")
    ap.add_argument("--column", action="append", default=[], help="column holding codes (repeatable); found by name when left out")
    ap.add_argument("--codes", help="code list file of the version you mean (.txt, .csv or .json)")
    ap.add_argument("--version", dest="stated_version", help="the code-set version the data should use, e.g. 2026 or 2.80")
    ap.add_argument("--formats", default=str(FORMATS_FILE), help="format rules JSON (default: references/code-formats.json)")
    ap.add_argument("--show", type=int, default=SHOW, help=f"findings listed per kind (default {SHOW})")
    ap.add_argument("--out", help="write every finding to this new CSV file; refuses to overwrite")
    args = ap.parse_args()

    data_path = pathlib.Path(args.dataset)
    if not data_path.is_file():
        return blocked(f"dataset {data_path} does not exist or is not a file")
    if data_path.suffix.lower() in (".xlsx", ".xls", ".pdf", ".parquet"):
        return blocked(f"{data_path.name} is not read; export it to CSV first")
    if args.out and pathlib.Path(args.out).exists():
        return blocked(f"--out file {args.out} already exists; give a new name")
    try:
        _, systems = load_formats(args.formats)
    except (OSError, ValueError) as exc:
        return blocked(f"format rules {args.formats} could not be read: {exc}")

    try:
        text = data_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return blocked(f"{data_path.name} could not be read as UTF-8 text: {exc}")
    delim = "\t" if data_path.suffix.lower() == ".tsv" else ","
    if delim == "," and text.count("\t") > text.count(","):
        delim = "\t"
    reader = csv.reader(text.splitlines(), delimiter=delim)
    rows = list(reader)
    if not rows or not any(c.strip() for c in rows[0]):
        return blocked(f"{data_path.name} is empty or has no header row")
    header = [h.strip() for h in rows[0]]
    lower = [h.lower() for h in header]

    system = None
    if args.system:
        system = resolve_system(args.system, systems)
        if not system:
            return blocked(f"unknown system '{args.system}'; use one of: {', '.join(systems)}")

    columns = []
    if args.column:
        for c in args.column:
            if c.strip().lower() not in lower:
                return blocked(f"column '{c}' is not in {data_path.name}; columns seen: {', '.join(header)}")
            columns.append(lower.index(c.strip().lower()))
    else:
        candidates = [system] if system else list(systems)
        found = {}
        for sid in candidates:
            pat = systems[sid].get("column_names")
            hits = [i for i, h in enumerate(lower) if pat and re.fullmatch(pat, h)]
            if hits:
                found[sid] = hits
        if system and not found and "code" in lower:
            found[system] = [lower.index("code")]
        if not found:
            return blocked(f"no code column found; columns seen: {', '.join(header)}. Name it with --column"
                           + ("" if system else " and give --system"))
        if not system:
            if len(found) > 1 and not all(s.startswith("icd") for s in found):
                return blocked(f"columns fit more than one system ({', '.join(found)}); give --system")
            if len(found) > 1:
                return blocked("an ICD column was found but ICD-10-CM and ICD-10 look alike; give --system icd10cm or icd10")
            system = next(iter(found))
        columns = found[system]
    if not system:
        return blocked("no --system given and it cannot be told from a named column; give --system")
    rule = systems[system]

    print(f"code-set-check: {data_path.name}, system {system} ({rule.get('label', system)})")
    print(f"columns checked: {', '.join(header[i] for i in columns)}")
    print(f"format rules: {pathlib.Path(args.formats).name}"
          + ("" if rule.get("verified") else " (written from memory, verified: false; replace with your own copy if it differs)"))

    code_list, list_version = None, None
    not_verified = []
    if args.codes:
        cpath = pathlib.Path(args.codes)
        if not cpath.is_file():
            return blocked(f"code list {cpath} does not exist")
        try:
            code_list, list_system, list_version = load_code_list(cpath, system)
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            return blocked(f"code list {cpath.name} could not be read: {exc}")
        if not code_list:
            return blocked(f"code list {cpath.name} holds no codes")
        if list_system and resolve_system(str(list_system), systems) not in (system, None):
            return blocked(f"code list {cpath.name} is for {list_system}, not {system}")
        if list_system and resolve_system(str(list_system), systems) is None:
            return blocked(f"code list {cpath.name} names an unknown system '{list_system}'")
        if args.stated_version and list_version and not version_matches(args.stated_version, str(list_version)):
            return blocked(f"code list {cpath.name} is version {list_version}, not the stated {args.stated_version}; "
                           "get the list for the stated version or confirm which version the data uses")
        inactive_n = sum(1 for v in code_list.values() if not v)
        print(f"code list: {cpath.name}, {len(code_list)} codes"
              + (f" ({inactive_n} marked inactive)" if inactive_n else "")
              + f", version {list_version or 'not stated'}"
              + (f", stated version {args.stated_version}" if args.stated_version else ""))
        if not list_version:
            not_verified.append(f"code list {cpath.name} states no version, so existence was checked against an undated list")
        elif not args.stated_version:
            print(f"note: no --version given; the list's own version {list_version} was used")
    else:
        print("code list: none given; only the format was checked")
        not_verified.append("existence: no code list given (--codes), so no code was looked up")

    findings = {"malformed": [], "unknown": [], "inactive": []}
    lowercase, blank, total = [], 0, 0
    distinct = set()
    for line_no, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        for ci in columns:
            cell = row[ci] if ci < len(row) else ""
            parts = [p.strip() for p in re.split(r"[|;]", cell) if p.strip()]
            if not parts:
                blank += 1
                continue
            for code in parts:
                total += 1
                distinct.add(code)
                problem, warn = check_format(code, system, rule)
                where = (line_no, header[ci], code)
                if warn:
                    lowercase.append(where)
                if problem:
                    findings["malformed"].append(where + (problem,))
                    continue
                if code_list is not None:
                    key = norm_key(code, system)
                    if key not in code_list:
                        findings["unknown"].append(where + (f"not in the code list{' ' + str(list_version) if list_version else ''}",))
                    elif not code_list[key]:
                        findings["inactive"].append(where + ("marked inactive in the code list",))

    print(f"codes read: {total} ({len(distinct)} distinct), blank cells: {blank}")
    ok_n = total - sum(len(v) for v in findings.values())
    print(f"well formed{' and in the list' if code_list is not None else ''}: {ok_n} of {total}")
    for kind, items in findings.items():
        print(f"{kind}: {len(items)}")
        for line_no, col, code, why in items[:args.show]:
            print(f"  FAIL {kind} line {line_no} {col}: {code!r} {why}")
        if len(items) > args.show:
            print(f"  ... {len(items) - args.show} more (use --show or --out)")
        if kind == "unknown" and items:
            uniq = sorted({c for _, _, c, _ in items})
            print(f"  distinct unknown codes: {', '.join(uniq[:args.show])}" + (" ..." if len(uniq) > args.show else ""))
    for line_no, col, code in lowercase[:args.show]:
        print(f"  warn line {line_no} {col}: {code!r} is in lower case; matched as upper case")
    for item in not_verified:
        print(f"NOT VERIFIED {item}")

    if args.out:
        out = pathlib.Path(args.out)
        try:
            with open(out, "x", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["line", "column", "code", "kind", "problem"])
                for kind, items in findings.items():
                    for line_no, col, code, why in items:
                        w.writerow([line_no, col, code, kind, why])
        except FileExistsError:
            return blocked(f"--out file {out} already exists; give a new name")
        print(f"findings written to {out} (new file)")

    print("This checks codes against the list and version you supplied. Not clinical, coding or billing advice; "
          "a qualified coder signs off.")
    bad = {k: len(v) for k, v in findings.items() if v}
    if bad:
        print("RESULT fail: " + ", ".join(f"{n} {k}" for k, n in bad.items()) + f" of {total} codes")
        return 1
    if total == 0:
        print(f"RESULT not verified: no codes found in {', '.join(header[i] for i in columns)}")
        return 2
    if not_verified:
        print("RESULT not verified: " + "; ".join(not_verified) + f"; all {total} codes are well formed")
        return 2
    print(f"RESULT pass: {total} codes well formed and in the {system} list version {list_version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
