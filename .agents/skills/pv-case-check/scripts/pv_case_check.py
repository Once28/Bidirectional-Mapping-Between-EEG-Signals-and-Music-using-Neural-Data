#!/usr/bin/env python3
"""Check a pharmacovigilance case export (one row per case) for valid-case minimums, date order,
seriousness and expectedness, and late cases against reporting clocks. Read-only.

  pv_case_check.py cases.csv
  pv_case_check.py cases.json                         a JSON list of case objects
  pv_case_check.py cases.csv --rules eu-gvp-vi --as-of 2026-12-10
  pv_case_check.py cases.csv --rules-file my-sop-clocks.json
  pv_case_check.py cases.csv --map case_id="Case No" --map patient="Pt Init"

What it checks, per case:
  minimum     the four valid-case elements: an identifiable patient (any patient column filled), an
              identifiable reporter (any reporter column filled), a suspect product and an adverse event.
              Values such as UNK, unknown, N/A count as empty (references/minimum-criteria.json).
  dates       onset not before exposure (drug start); receipt not before onset; submission not before
              receipt. Partial dates (2026-11, 2026) are compared as ranges; an overlap is not verified.
  fields      seriousness and expectedness filled with a value the script can read (yes/no, serious,
              non-serious, expected/unexpected, listed/unlisted).
  clock       the first rule of the rule set that matches the case gives the days allowed from receipt
              (day 0). Submitted after that: late (fail). Not submitted and past the due date on --as-of:
              overdue (fail). Not submitted and still inside the clock: listed with its due date.
Duplicate case ids are a warning; each row is still checked.

Rule sets (references/clock-rules.json, unverified): ich-e2d (default: serious and unexpected, 15 days)
and eu-gvp-vi (serious 15 days, non-serious 90 days). Your SOP or local rules may differ: pass
--rules-file with the same shape. This checks an export against the rules you choose. It is not
regulatory advice; a qualified person (for example the QPPV or safety physician) signs off.

Canonical columns (found by common names; --map canonical=header, repeatable, adds or renames one):
  case_id suspect_product adverse_event exposure_date onset_date receipt_date submitted_date serious
  expected, plus the groups patient and reporter (any number of columns each).
Dates: YYYY-MM-DD, YYYY-MM, YYYY, DD-MMM-YYYY (05-NOV-2026) or YYYYMMDD.

Exit codes: 0 = pass, 1 = fail (a missing minimum element, dates out of order, seriousness or
            expectedness empty, a late or overdue case), 2 = not verified (a date it could not read or
            order, a value it could not read) or blocked (no file, no cases, columns it cannot map).
            The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
REFS = HERE.parent / "references"

ALIASES = {
    "case_id": ["case_id", "case_number", "case_no", "safety_report_id", "case", "aer_no", "worldwide_case_id"],
    "suspect_product": ["suspect_product", "product", "suspect_drug", "drug", "medicinal_product", "product_name"],
    "adverse_event": ["adverse_event", "event", "event_term", "reaction", "meddra_pt", "preferred_term", "pt"],
    "exposure_date": ["exposure_date", "drug_start_date", "therapy_start_date", "start_date", "first_dose_date"],
    "onset_date": ["onset_date", "event_onset_date", "reaction_onset_date", "onset"],
    "receipt_date": ["receipt_date", "initial_receipt_date", "received_date", "date_received", "day_0", "day0"],
    "submitted_date": ["submitted_date", "submission_date", "date_submitted", "report_sent_date", "sent_date"],
    "serious": ["serious", "seriousness", "is_serious"],
    "expected": ["expected", "expectedness", "listedness", "listed", "labelled", "labeled"],
}
GROUP_ALIASES = {
    "patient": ["patient_initials", "initials", "patient_id", "patient", "age", "patient_age", "age_group",
                "sex", "patient_sex", "gender", "date_of_birth", "dob", "birth_date"],
    "reporter": ["reporter_name", "reporter", "reporter_type", "reporter_qualification", "qualification",
                 "reporter_contact", "reporter_email", "reporter_phone", "reporter_country"],
}
REQUIRED = ["case_id", "suspect_product", "adverse_event", "receipt_date", "serious", "expected"]
YES = {"y", "yes", "true", "1"}
NO = {"n", "no", "false", "0"}
SERIOUS = {"serious": True, "non-serious": False, "nonserious": False, "non serious": False, "not serious": False}
EXPECTED = {"expected": True, "listed": True, "labelled": True, "labeled": True, "unexpected": False,
            "unlisted": False, "unlabelled": False, "unlabeled": False, "not listed": False}
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                      "nov", "dec"], 1)}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def month_end(y, m):
    nxt = datetime.date(y + (m == 12), m % 12 + 1, 1)
    return nxt - datetime.timedelta(days=1)


def parse_date(text):
    """Return (earliest, latest) for a full or partial date; None if empty; ValueError if unreadable."""
    s = (text or "").strip()
    if s == "" or s.lower() in ("unk", "unknown", "na", "n/a", "-"):
        return None
    try:
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s) or re.fullmatch(r"(\d{4})(\d{2})(\d{2})", s)
        if m:
            d = datetime.date(int(m[1]), int(m[2]), int(m[3]))
            return d, d
        m = re.fullmatch(r"(\d{1,2})[- ]([A-Za-z]{3})[- ](\d{4})", s)
        if m and m[2].lower() in MONTHS:
            d = datetime.date(int(m[3]), MONTHS[m[2].lower()], int(m[1]))
            return d, d
        m = re.fullmatch(r"(\d{4})-(\d{2})", s)
        if m:
            y, mo = int(m[1]), int(m[2])
            return datetime.date(y, mo, 1), month_end(y, mo)
        m = re.fullmatch(r"(\d{4})", s)
        if m:
            y = int(m[1])
            return datetime.date(y, 1, 1), datetime.date(y, 12, 31)
    except ValueError:
        pass
    raise ValueError(s)


def flag(text, words):
    s = (text or "").strip().lower()
    if s == "":
        return None
    if s in YES:
        return True
    if s in NO:
        return False
    if s in words:
        return words[s]
    raise ValueError(text)


def read_rows(path):
    if path.suffix.lower() == ".json":
        data = load_json(path)
        if isinstance(data, dict):
            data = data.get("cases", [])
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise ValueError("a JSON export must be a list of case objects (or {\"cases\": [...]})")
        headers = []
        for r in data:
            for k in r:
                if k not in headers:
                    headers.append(k)
        return headers, [{k: "" if v is None else str(v) for k, v in r.items()} for r in data], "item"
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader), "row"


def map_columns(headers, mapping):
    normed = {norm(h): h for h in headers}
    found, groups = {}, {"patient": [], "reporter": []}
    for canon, actual in mapping:
        h = actual if actual in headers else normed.get(norm(actual))
        if h is None:
            raise KeyError(f"--map {canon}={actual}: no column named {actual!r}")
        if canon in groups:
            groups[canon].append(h)
        else:
            found[canon] = h
    used = set(found.values()) | {h for g in groups.values() for h in g}
    for canon, names in ALIASES.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed[n] not in used:
                found[canon] = normed[n]
                used.add(normed[n])
                break
    for g, names in GROUP_ALIASES.items():
        for n in names:
            if n in normed and normed[n] not in used:
                groups[g].append(normed[n])
                used.add(normed[n])
    return found, groups


def rule_days(rules, serious, expected):
    known = {"serious": serious, "expected": expected}
    for rule in rules:
        when = rule.get("when", {})
        if any(known[k] is not None and known[k] != v for k, v in when.items()):
            continue
        if any(known[k] is None for k in when):
            return "unknown"
        return int(rule["days"])
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cases", type=pathlib.Path, help="CSV (one row per case) or JSON list of cases")
    ap.add_argument("--rules", default="ich-e2d", help="rule set in references/clock-rules.json (default ich-e2d)")
    ap.add_argument("--rules-file", type=pathlib.Path, help="your own clock rules, same shape as clock-rules.json")
    ap.add_argument("--as-of", help="date for open cases, YYYY-MM-DD (default: today)")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    args = ap.parse_args()

    print(f"pv-case-check: {args.cases}")
    if not args.cases.exists():
        print(f"blocked: {args.cases} does not exist; give the path of the case export")
        return 2
    if args.cases.is_dir():
        print("blocked: give one CSV or JSON export file, not a folder")
        return 2

    try:
        crit = load_json(REFS / "minimum-criteria.json")
        empty = {v.lower() for v in crit["empty_values"]["value"]}
        rules_doc = load_json(args.rules_file) if args.rules_file else load_json(REFS / "clock-rules.json")
        sets = rules_doc.get("rule_sets", {})
        if args.rules not in sets:
            print(f"blocked: rule set {args.rules!r} not found; available: {', '.join(sets) or 'none'}")
            return 2
        rule_set = sets[args.rules]
        rules = rule_set["value"]
    except (OSError, ValueError, KeyError) as exc:
        print(f"blocked: cannot read a rules or reference file ({exc})")
        return 2
    rules_text = "; ".join(
        f"{' and '.join(f'{k}={v}' for k, v in r.get('when', {}).items()) or 'every case'}: {r['days']} days"
        for r in rules)
    print(f"rule set: {args.rules} ({rules_text})")
    if not rule_set.get("verified", False):
        print("  note: these clock rules are unverified example values; confirm them against your SOP")

    try:
        as_of = datetime.date.fromisoformat(args.as_of) if args.as_of else datetime.date.today()
    except ValueError:
        print(f"blocked: --as-of {args.as_of!r} is not YYYY-MM-DD")
        return 2

    mapping = []
    for item in args.map:
        canon, _, actual = item.partition("=")
        canon = canon.strip()
        if not actual or (canon not in ALIASES and canon not in GROUP_ALIASES):
            print(f"blocked: --map {item!r}: {canon!r} is not a canonical name; use one of "
                  f"{', '.join(list(ALIASES) + list(GROUP_ALIASES))}")
            return 2
        mapping.append((canon, actual.strip()))

    try:
        headers, rows, unit = read_rows(args.cases)
    except (OSError, ValueError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {args.cases.name} ({exc})")
        return 2
    if not rows:
        print("blocked: no cases in the export")
        return 2
    try:
        cols, groups = map_columns(headers, mapping)
    except KeyError as exc:
        print(f"blocked: {exc.args[0]}")
        return 2
    missing = [c for c in REQUIRED if c not in cols] + [g for g in groups if not groups[g]]
    if missing:
        print(f"columns seen: {', '.join(headers)}")
        print(f"blocked: no column for {', '.join(missing)}; name it with --map, for example --map {missing[0]}=\"<header>\"")
        return 2
    print(f"columns: {', '.join(f'{k}={v}' for k, v in cols.items())}; patient={'+'.join(groups['patient'])}; "
          f"reporter={'+'.join(groups['reporter'])}")
    fails, unverified, warns, info = [], [], [], []
    for opt in ("exposure_date", "onset_date", "submitted_date"):
        if opt not in cols:
            what = "the reporting clock" if opt == "submitted_date" else "date order"
            unverified.append(f"all cases: no {opt} column, so {what} is not verified")
    seen = {}
    counts = {"minimum": 0, "dates": 0, "fields": 0, "clock": 0}
    for i, row in enumerate(rows, 2 if unit == "row" else 1):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else ""
        cid = get("case_id") or f"({unit} {i})"
        where = f"{cid} ({unit} {i})"
        if get("case_id") in seen:
            warns.append(f"{cid}: duplicate case id ({unit}s {seen[get('case_id')]} and {i}); each row is checked")
        elif get("case_id"):
            seen[get("case_id")] = i
        if not get("case_id"):
            fails.append(f"{where}: no case id")

        def filled(c):
            return (row.get(c) or "").strip().lower() not in empty
        lacking = []
        if not any(filled(h) for h in groups["patient"]):
            lacking.append("identifiable patient")
        if not any(filled(h) for h in groups["reporter"]):
            lacking.append("identifiable reporter")
        if not filled(cols["suspect_product"]):
            lacking.append("suspect product")
        if not filled(cols["adverse_event"]):
            lacking.append("adverse event")
        if lacking:
            fails.append(f"{where}: minimum element missing: {', '.join(lacking)} (not a valid case yet)")
        else:
            counts["minimum"] += 1

        dates = {}
        for c in ("exposure_date", "onset_date", "receipt_date", "submitted_date"):
            if c not in cols:
                continue
            try:
                dates[c] = parse_date(get(c))
            except ValueError as exc:
                unverified.append(f"{where}: {c} {exc.args[0]!r} is not a date it can read")
                dates[c] = "bad"
        order_ok = True
        for a, b, words in (("exposure_date", "onset_date", "onset is before exposure (drug start)"),
                            ("onset_date", "receipt_date", "receipt is before onset"),
                            ("receipt_date", "submitted_date", "submission is before receipt")):
            da, db = dates.get(a), dates.get(b)
            if da == "bad" or db == "bad":
                order_ok = False
                continue
            if not da or not db:
                if b != "submitted_date" and a in cols and b in cols:
                    unverified.append(f"{where}: {a if not da else b} empty, so '{b} after {a}' is not verified")
                    order_ok = False
                continue
            if db[1] < da[0]:
                fails.append(f"{where}: {words}: {a} {get(a)}, {b} {get(b)}")
                order_ok = False
            elif db[0] < da[1]:
                unverified.append(f"{where}: partial dates {a} {get(a)} and {b} {get(b)} overlap; order not verified")
                order_ok = False
        if order_ok and all(c in cols for c in ("exposure_date", "onset_date")):
            counts["dates"] += 1

        vals = {}
        field_ok = True
        for c, words, label in (("serious", SERIOUS, "seriousness"), ("expected", EXPECTED, "expectedness")):
            try:
                vals[c] = flag(get(c), words)
                if vals[c] is None:
                    fails.append(f"{where}: {label} not filled")
                    field_ok = False
            except ValueError:
                vals[c] = None
                unverified.append(f"{where}: {label} value {get(c)!r} is not one it can read (yes/no, "
                                  f"{'serious/non-serious' if c == 'serious' else 'expected/unexpected, listed/unlisted'})")
                field_ok = False
        if field_ok:
            counts["fields"] += 1

        days = rule_days(rules, vals["serious"], vals["expected"])
        receipt = dates.get("receipt_date")
        if days == "unknown":
            unverified.append(f"{where}: clock not verified (seriousness or expectedness unknown)")
            continue
        if days is None:
            counts["clock"] += 1
            continue
        if "submitted_date" not in cols:
            continue
        if receipt in (None, "bad"):
            if receipt is None:
                unverified.append(f"{where}: no receipt date, so the {days}-day clock is not verified")
            continue
        if receipt[0] != receipt[1]:
            unverified.append(f"{where}: receipt date {get('receipt_date')} is partial; the clock is not verified")
            continue
        due = receipt[0] + datetime.timedelta(days=days)
        sub = dates.get("submitted_date")
        if sub == "bad":
            continue
        if sub:
            late = (sub[0] - receipt[0]).days
            if sub[0] > due:
                fails.append(f"{where}: late: submitted {get('submitted_date')}, day {late} of a {days}-day clock "
                             f"(due {due.isoformat()})")
            elif sub[1] > due:
                unverified.append(f"{where}: submitted date {get('submitted_date')} is partial and spans the due date "
                                  f"{due.isoformat()}; clock not verified")
            else:
                counts["clock"] += 1
        elif as_of > due:
            fails.append(f"{where}: overdue: not submitted, due {due.isoformat()} ({days}-day clock), "
                         f"{(as_of - due).days} days past on {as_of.isoformat()}")
        else:
            counts["clock"] += 1
            info.append(f"{where}: open, due {due.isoformat()} ({days}-day clock, {(due - as_of).days} days left)")

    n = len(rows)
    print(f"checked {n} cases as of {as_of.isoformat()}")
    print(f"  minimum elements complete: {counts['minimum']} of {n}")
    print(f"  date order fully checked and in order: {counts['dates']} of {n}")
    print(f"  seriousness and expectedness readable: {counts['fields']} of {n}")
    print(f"  inside their clock or with no clock: {counts['clock']} of {n}")
    for line in fails:
        print(f"FAIL {line}")
    for line in unverified:
        print(f"NOT VERIFIED {line}")
    for line in warns:
        print(f"WARN {line}")
    for line in info:
        print(f"OPEN {line}")
    print("Not regulatory advice: a qualified person signs off on validity, seriousness, expectedness and reporting.")
    if fails:
        print(f"RESULT fail: {len(fails)} finding(s) in {len({f.split(' (')[0] for f in fails})} case(s)")
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} check(s) could not run")
        return 2
    print(f"RESULT pass: {n} cases have the four minimum elements, dates in order, seriousness and expectedness, "
          f"and no late case under {args.rules}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
