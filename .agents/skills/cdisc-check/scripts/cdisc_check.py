#!/usr/bin/env python3
"""Check SDTM-style clinical datasets (one CSV per domain) against a small dated rule file. Read-only.

  cdisc_check.py sdtm/                         a folder of CSV files: dm.csv, ae.csv, ...
  cdisc_check.py dm.csv ae.csv                 named files
  cdisc_check.py sdtm/ --rules my-rules.json   your own rule file (same shape as references/sdtm-rules.json)
  cdisc_check.py sdtm/ --domain AE=adverse.csv a file whose name is not the domain code

The domain of a file is its name (ae.csv -> AE) unless --domain says otherwise; a file whose name is not a
two-letter code takes the code from its DOMAIN column when that holds one code. Variable names are read
in upper case. What it checks, per domain:
  required    every required variable of the domain is a column, and no row leaves it empty
  domain      the DOMAIN column holds the domain code on every row
  terms       variables with a term list hold only listed values (case matters: CDISC terms are upper case);
              a partial list ("complete": false) makes an unlisted value not verified instead of a failure
  dates       every variable ending in DTC is ISO 8601: YYYY, YYYY-MM, YYYY-MM-DD, optional Thh:mm[:ss[.f]]
              and optional Z or +hh:mm; components are real calendar values. A value that writes an
              unknown part as a dash ("2026---15", "2026-03-12T-:30") is not verified, not passed
  keys        the key variables are unique (DM: STUDYID+USUBJID; others STUDYID+USUBJID+--SEQ),
              --SEQ is a whole number, and every USUBJID outside DM is in DM (when DM is given)
A domain the rule file does not know gets the date, key and DM checks only; its required variables are
not verified. .xpt files are not read: export them to CSV first.

The rule file is an example subset written from memory of SDTMIG 3.4 and CDISC CT (see its "verified"
fields). It is not the full standard and not a replacement for a conformance validator. Not regulatory
advice; a qualified person signs off on submission data.

Exit codes: 0 = pass, 1 = fail (a missing or empty required variable, a wrong DOMAIN value, an unlisted term,
            a bad date, a duplicate key, a non-numeric --SEQ, a subject missing from DM),
            2 = not verified (an unknown domain, a value outside a partial term list, an .xpt file skipped)
                or blocked (no CSV found, a file that cannot be read). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT_RULES = HERE.parent / "references" / "sdtm-rules.json"
ISO = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2})(?:T(\d{2})(?::(\d{2})(?::(\d{2})(?:\.\d+)?)?)?"
                 r"(Z|[+-]\d{2}:\d{2})?)?)?)?$")
DOMAIN_CODE = re.compile(r"^[A-Z]{2}$")
# SDTM writes an unknown middle component as a dash ("2026---15", "2026-03-12T-:30"); not judged here.
DASHED = re.compile(r"^(?:\d{4}|-)(?:-(?:\d{2}|-)(?:-(?:\d{2}|-)(?:T(?:\d{2}|-)(?::(?:\d{2}|-)(?::(?:\d{2}|-))?)?)?)?)?$")
LINE = "\x00line"  # spreadsheet line number of a row (header is line 1)


def val(entry):
    return entry.get("value") if isinstance(entry, dict) else entry


def bad_date(text):
    """Return None if text is a valid ISO 8601 (partial) date/time, else the reason."""
    m = ISO.match(text)
    if not m:
        return "not ISO 8601"
    y, mo, d, hh, mi, ss = m.group(1, 2, 3, 4, 5, 6)
    if mo and not 1 <= int(mo) <= 12:
        return "month out of range"
    if d:
        try:
            datetime.date(int(y), int(mo), int(d))
        except ValueError:
            return "day out of range"
    if hh and int(hh) > 23:
        return "hour out of range"
    if mi and int(mi) > 59:
        return "minute out of range"
    if ss and int(ss) > 59:
        return "second out of range"
    return None


def read_csv(path):
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh)
        start = 1
        for r in reader:
            rows.append((start, r))
            start = reader.line_num + 1
    if not rows:
        raise ValueError("empty file")
    head = [h.strip().upper() for h in rows[0][1]]
    dup = sorted({h for h in head if h and head.count(h) > 1})
    if dup:
        raise ValueError(f"variable named twice in the header: {', '.join(dup)}")
    out = []
    for line, r in rows[1:]:
        if not any(c.strip() for c in r):
            continue
        r = r + [""] * (len(head) - len(r))
        row = {h: r[i].strip() for i, h in enumerate(head)}
        row[LINE] = line
        out.append(row)
    return head, out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", type=pathlib.Path, help="a folder of CSV files, or CSV files")
    ap.add_argument("--rules", type=pathlib.Path, default=DEFAULT_RULES, help="rule file (JSON)")
    ap.add_argument("--domain", action="append", default=[], metavar="CODE=FILE",
                    help="name the domain of a file whose name is not the code (repeatable)")
    ap.add_argument("--max-list", type=int, default=10, help="most findings printed per check (default 10)")
    args = ap.parse_args()

    try:
        rules = json.loads(args.rules.read_text())
    except (OSError, ValueError) as e:
        print(f"blocked: cannot read rule file {args.rules}: {e}")
        return 2
    if not isinstance(rules, dict) or not isinstance(rules.get("domains", {}), dict):
        print(f"blocked: rule file {args.rules} is not in the shape of references/sdtm-rules.json")
        return 2
    std = val(rules.get("standard", {})) or "unknown"
    ct = val(rules.get("ct_package", {})) or "unknown"
    print(f"rules: {args.rules.name} | standard {std} | CT {ct}")
    def any_unverified(node):
        if isinstance(node, dict):
            return node.get("verified") is False or any(any_unverified(x) for x in node.values())
        if isinstance(node, list):
            return any(any_unverified(x) for x in node)
        return False
    if any_unverified(rules):
        print("note: rule values are marked unverified (written from memory, not read from the standard); "
              "replace them with your study's SDTMIG version and CT package")

    named = {}
    for spec in args.domain:
        if "=" not in spec:
            print(f"blocked: --domain needs CODE=FILE, got {spec!r}")
            return 2
        code, f = spec.split("=", 1)
        named[pathlib.Path(f).resolve()] = code.strip().upper()

    files, xpt = [], []
    for p in args.paths:
        if p.is_dir():
            for f in sorted(p.iterdir()):
                if f.suffix.lower() == ".csv":
                    files.append(f)
                elif f.suffix.lower() == ".xpt":
                    xpt.append(f)
        elif p.is_file():
            (xpt if p.suffix.lower() == ".xpt" else files).append(p)
        else:
            print(f"blocked: {p} not found")
            return 2
    for p in named:
        if p not in [f.resolve() for f in files]:
            print(f"blocked: --domain names {p}, which is not among the files given")
            return 2
    if not files:
        if xpt:
            print(f"blocked: only .xpt files found ({len(xpt)}); export each domain to CSV and run again")
        else:
            print("blocked: no CSV files found; give a folder of domain CSVs (dm.csv, ae.csv, ...) or the files")
        return 2

    fails, notver = [], []
    datasets = {}
    for f in files:
        code = named.get(f.resolve(), f.stem.upper())
        try:
            head, rows = read_csv(f)
        except (OSError, UnicodeDecodeError, csv.Error, ValueError) as e:
            print(f"blocked: cannot read {f.name}: {e}")
            return 2
        if f.resolve() not in named and not DOMAIN_CODE.match(code) and "DOMAIN" in head:
            found = {r["DOMAIN"] for r in rows if r["DOMAIN"]}
            if len(found) == 1 and DOMAIN_CODE.match(next(iter(found))):
                code = found.pop()
                print(f"{f.name}: domain {code} taken from the DOMAIN column")
        if code in datasets:
            print(f"blocked: two files map to domain {code}; name them with --domain")
            return 2
        datasets[code] = (f, head, rows)
    for f in xpt:
        notver.append(f"{f.name}: .xpt not read; export it to CSV to check it")

    dm_subjects = None
    if "DM" in datasets:
        _, head, rows = datasets["DM"]
        if "USUBJID" in head:
            dm_subjects = {r["USUBJID"] for r in rows if r["USUBJID"]}

    terms = rules.get("terms", {})
    lim = args.max_list

    def add(bucket, items, label):
        for i, item in enumerate(items):
            if i == lim:
                bucket.append(f"{label}: ... and {len(items) - lim} more")
                break
            bucket.append(item)

    for code, (f, head, rows) in datasets.items():
        print(f"\n{code} ({f.name}): {len(rows)} rows, {len(head)} variables")
        dfail_start = len(fails)
        known = rules.get("domains", {}).get(code)
        if not DOMAIN_CODE.match(code):
            notver.append(f"{f.name}: '{code}' is not a two-letter domain code; name it with --domain CODE={f.name}")
        if known is None:
            notver.append(f"{code}: no rules for this domain in {args.rules.name}; required variables not verified")
            req = ["STUDYID", "DOMAIN", "USUBJID"] if DOMAIN_CODE.match(code) else []
            seq = f"{code}SEQ"
            keys = ["STUDYID", "USUBJID", seq] if seq in head else []
        else:
            req = list(val(known.get("required", [])) or [])
            keys = list(val(known.get("keys", [])) or [])

        # required variables
        missing = [v for v in req if v not in head]
        for v in missing:
            fails.append(f"{code}: required variable {v} is not a column")
        empty = []
        for v in req:
            if v in head:
                rws = [str(r[LINE]) for r in rows if not r[v]]
                if rws:
                    empty.append(f"{code}: required variable {v} empty on {len(rws)} row(s) (line {', '.join(rws[:5])})")
        add(fails, empty, f"{code} empty required")
        if not missing and not empty:
            print(f"  required: {len(req)} variables present and filled")

        # DOMAIN value
        if "DOMAIN" in head and DOMAIN_CODE.match(code):
            wrong = [f"{code}: line {r[LINE]} DOMAIN is '{r['DOMAIN']}', expected '{code}'"
                     for r in rows if r["DOMAIN"] and r["DOMAIN"] != code]
            add(fails, wrong, f"{code} DOMAIN")

        # controlled terms
        checked_terms = []
        for var, entry in terms.items():
            if var not in head:
                continue
            allowed = set(val(entry) or [])
            complete = entry.get("complete", True) if isinstance(entry, dict) else True
            checked_terms.append(var)
            bad = [(r[LINE], r[var]) for r in rows if r[var] and r[var] not in allowed]
            items = [f"{code}: line {ln} {var} = '{v}' is not in the term list" for ln, v in bad]
            if complete:
                add(fails, items, f"{code} {var}")
            else:
                add(notver, [s + " (partial list)" for s in items], f"{code} {var}")
        if checked_terms:
            print(f"  terms checked: {', '.join(checked_terms)}")

        # dates
        dtc = [v for v in head if v.endswith("DTC")]
        bad_dates, dashed = [], []
        for v in dtc:
            for r in rows:
                if r[v]:
                    why = bad_date(r[v])
                    if why and DASHED.match(r[v]) and ("--" in r[v] or "T-" in r[v] or r[v].startswith("-")):
                        dashed.append(f"{code}: line {r[LINE]} {v} = '{r[v]}' uses dashes for unknown parts; "
                                      "not checked")
                    elif why:
                        bad_dates.append(f"{code}: line {r[LINE]} {v} = '{r[v]}' ({why})")
        add(fails, bad_dates, f"{code} dates")
        add(notver, dashed, f"{code} dashed dates")
        if dtc:
            print(f"  dates checked: {', '.join(dtc)}")

        # keys
        seqvar = f"{code}SEQ"
        if seqvar in head:
            nonint = [f"{code}: line {r[LINE]} {seqvar} = '{r[seqvar]}' is not a whole number"
                      for r in rows if r[seqvar] and not re.fullmatch(r"\d+(\.0+)?", r[seqvar])]
            add(fails, nonint, f"{code} {seqvar}")
        if keys and all(k in head for k in keys):
            seen, dups = {}, []
            for r in rows:
                key = tuple(r[k] for k in keys)
                if not all(key):
                    continue
                if key in seen:
                    dups.append(f"{code}: duplicate key {'+'.join(keys)} = {'/'.join(key)} on lines {seen[key]} and {r[LINE]}")
                else:
                    seen[key] = r[LINE]
            add(fails, dups, f"{code} keys")
            print(f"  keys checked: {'+'.join(keys)}")
        elif keys:
            notver.append(f"{code}: key {'+'.join(keys)} not checked; a key variable is not a column")

        # subjects in DM
        if code != "DM" and "USUBJID" in head:
            if dm_subjects is None:
                notver.append(f"{code}: subjects not checked against DM (no DM file with USUBJID given)")
            else:
                orphans = sorted({r["USUBJID"] for r in rows if r["USUBJID"] and r["USUBJID"] not in dm_subjects})
                add(fails, [f"{code}: USUBJID {s} is not in DM" for s in orphans], f"{code} DM")
        if len(fails) == dfail_start:
            print("  no failures in this domain")

    print()
    for x in fails:
        print(f"FAIL {x}")
    for x in notver:
        print(f"NOT VERIFIED {x}")
    print(f"\nchecked {len(datasets)} domain file(s): {', '.join(sorted(datasets))}; "
          f"{len(fails)} failure(s), {len(notver)} not verified")
    print("Checked against the rule file above only; not a full CDISC conformance check and not regulatory advice.")
    if fails:
        print(f"RESULT fail: {len(fails)} finding(s), first: {fails[0]}")
        return 1
    if notver:
        print(f"RESULT not verified: {len(notver)} item(s), first: {notver[0]}")
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
