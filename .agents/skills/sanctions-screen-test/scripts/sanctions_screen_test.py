#!/usr/bin/env python3
"""Test a sanctions screening setup: is the list current, and did the known test names give the expected hits and misses. Read-only.

  sanctions_screen_test.py --list list.csv --tests test-names.csv --results screening-export.csv
  sanctions_screen_test.py --list list.csv --list-date 2026-12-08 --max-age 3 --as-of 2026-12-10 ...
  sanctions_screen_test.py --list list.csv --columns entry_id,name,program --tests t.csv --results r.csv

The three inputs (CSV, UTF-8):
  --list     the screening list file your system screens against. Its date comes from --list-date, a date
             column (list_date, publish_date, published, last_updated, as_of) or a first-lines comment
             such as "# list date: 2026-12-08". No date found = not verified.
  --tests    your test name set: test_id, name, variant (exact | transliterated | fuzzy | control),
             expected (hit | miss), and optionally expected_entry (the list entry_id it should match).
  --results  your screening tool's export after you ran the test names through it: test_id (or name),
             a hit column (hit, match, alert, result, status, decision) and optionally matched_entry.

What it checks:
  list current   the list date is not in the future and not older than --max-age days on --as-of
  list columns   every column in --columns (default from references/screening-defaults.json) is present
  list rows      the list has at least one entry with a name
  test set       has exact, transliterated and fuzzy variants (a missing kind = not verified);
                 every expected_entry is on the list (else that test is not verified)
  each test      expected hit but no hit = FAIL missed hit; expected miss but hit = FAIL false positive;
                 hit on a different entry than expected_entry = FAIL wrong entry;
                 no result row or an unreadable hit value = not verified
  extra          result rows with no test = warning

It does not screen anyone and does not judge whether your matching threshold is right for your risk. It
checks your export against your own expectations and policy settings. Not legal or compliance advice; a
qualified compliance officer signs off.

Exit codes: 0 = pass, 1 = fail (stale, future-dated, empty or wrong-columned list, a missed hit, a false
            positive, a wrong entry), 2 = not verified (no list date, a variant kind missing, a test without a
            result) or blocked (a file missing, columns it cannot find). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
DEFAULTS_FILE = HERE.parent / "references" / "screening-defaults.json"

DATE_COLS = ["list_date", "publish_date", "published", "last_updated", "as_of"]
TEST_ALIASES = {
    "test_id": ["test_id", "id", "case_id", "test"],
    "name": ["name", "test_name", "full_name", "screened_name"],
    "variant": ["variant", "kind", "variant_type", "type"],
    "expected": ["expected", "expect", "expected_result", "should"],
    "expected_entry": ["expected_entry", "list_entry", "entry_id", "expected_id", "target_entry"],
}
RESULT_ALIASES = {
    "test_id": ["test_id", "id", "case_id", "test", "reference", "ref"],
    "name": ["name", "screened_name", "input_name", "full_name"],
    "hit": ["hit", "match", "alert", "result", "status", "decision", "outcome"],
    "matched_entry": ["matched_entry", "matched_id", "match_id", "entry_id", "list_id", "matched_uid"],
}


def norm(s):
    return re.sub(r"[^a-z0-9]+", "_", str(s).strip().lower()).strip("_")


def parse_date(text):
    text = (text or "").strip()[:10]
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


def read_csv(path):
    """Return (header list, rows, comment lines before the header)."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        raw = fh.read().splitlines()
    comments = []
    while raw and raw[0].lstrip().startswith("#"):
        comments.append(raw.pop(0))
    reader = csv.DictReader(raw)
    headers = reader.fieldnames or []
    rows = [r for r in reader if any((v or "").strip() for v in r.values() if isinstance(v, str))]
    return headers, rows, comments


def find_cols(headers, aliases):
    normed = {norm(h): h for h in headers}
    found = {}
    for canon, names in aliases.items():
        for n in names:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    return found


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", dest="list_file", type=pathlib.Path, help="the screening list CSV")
    ap.add_argument("--tests", type=pathlib.Path, help="the test name set CSV")
    ap.add_argument("--results", type=pathlib.Path, help="the screening tool's export for the test names")
    ap.add_argument("--list-date", help="the list's publish date, YYYY-MM-DD, if the file does not carry it")
    ap.add_argument("--max-age", type=int, help="oldest allowed list age in days (default from the defaults file)")
    ap.add_argument("--as-of", help="the date to judge age on, YYYY-MM-DD (default today)")
    ap.add_argument("--columns", help="comma-separated columns the list must have (default from the defaults file)")
    ap.add_argument("--hit-word", action="append", default=[], help="another export value that means a hit")
    ap.add_argument("--miss-word", action="append", default=[], help="another export value that means no hit")
    ap.add_argument("--defaults", type=pathlib.Path, default=DEFAULTS_FILE, help="defaults JSON (see references/)")
    args = ap.parse_args()

    for flag, p in (("--list", args.list_file), ("--tests", args.tests), ("--results", args.results)):
        if p is None:
            print(f"blocked: {flag} is required (see --help)")
            return 2
        if not p.is_file():
            print(f"blocked: {flag} file {p} does not exist")
            return 2
    try:
        cfg = json.loads(args.defaults.read_text())
    except (OSError, ValueError) as e:
        print(f"blocked: cannot read defaults file {args.defaults}: {e}")
        return 2
    as_of = parse_date(args.as_of) if args.as_of else datetime.date.today()
    if as_of is None:
        print(f"blocked: --as-of {args.as_of!r} is not YYYY-MM-DD")
        return 2
    max_age = args.max_age if args.max_age is not None else int(cfg["max_age_days"]["value"])
    columns = [c.strip() for c in args.columns.split(",") if c.strip()] if args.columns \
        else list(cfg["expected_columns"]["value"])
    kinds = list(cfg["variant_kinds"]["value"])
    hit_words = {w.lower() for w in cfg["hit_words"]["value"] + args.hit_word}
    miss_words = {w.lower() for w in cfg["miss_words"]["value"] + args.miss_word}

    fails, nv, warns = [], [], []
    print(f"rule set: {cfg['rule_set']['value']} (verified: {cfg['rule_set']['verified']})")
    for key in ("max_age_days", "expected_columns"):
        if not cfg[key].get("verified"):
            print(f"note: default {key} is an unverified example setting; use your own policy value")

    # ---- the list
    lh, lrows, lcomments = read_csv(args.list_file)
    lcols = {norm(h): h for h in lh}
    print(f"\nLIST {args.list_file.name}: {len(lrows)} entries, columns: {', '.join(lh) or '(none)'}")
    missing = [c for c in columns if norm(c) not in lcols]
    if missing:
        fails.append(f"list is missing expected column(s): {', '.join(missing)}")
    else:
        print(f"  columns ok: {', '.join(columns)}")
    name_col = lcols.get("name")
    named = [r for r in lrows if name_col and (r.get(name_col) or "").strip()]
    if not named:
        fails.append("list is empty: no entry with a name")
    else:
        print(f"  {len(named)} entries with a name")

    list_date, date_from = None, ""
    if args.list_date:
        list_date, date_from = parse_date(args.list_date), "--list-date"
        if list_date is None:
            print(f"blocked: --list-date {args.list_date!r} is not YYYY-MM-DD")
            return 2
    if list_date is None:
        for dc in DATE_COLS:
            if dc in lcols:
                vals = {parse_date(r.get(lcols[dc])) for r in lrows} - {None}
                if vals:
                    list_date, date_from = max(vals), f"column {lcols[dc]}"
                    if len(vals) > 1:
                        warns.append(f"list has {len(vals)} different dates in {lcols[dc]}; the latest is used")
                    break
    if list_date is None:
        for line in lcomments:
            m = re.search(r"(\d{4}-\d{2}-\d{2})", line)
            if m and re.search(r"date|publish|updated|as of", line, re.I):
                list_date, date_from = parse_date(m.group(1)), "header comment"
                break
    if list_date is None:
        nv.append("list date: none found (give --list-date, a list_date column or a '# list date:' line)")
    else:
        age = (as_of - list_date).days
        print(f"  list date {list_date} (from {date_from}), {age} days old on {as_of}, limit {max_age}")
        if age < 0:
            fails.append(f"list is dated {list_date}, after {as_of}")
        elif age > max_age:
            fails.append(f"list is stale: dated {list_date}, {age} days old on {as_of}, limit {max_age} days")
    entry_col = lcols.get("entry_id") or lcols.get("uid") or lcols.get("id")
    entries = {(r.get(entry_col) or "").strip() for r in lrows} if entry_col else set()

    # ---- the test set
    th, trows, _ = read_csv(args.tests)
    tcol = find_cols(th, TEST_ALIASES)
    need = [c for c in ("name", "variant", "expected") if c not in tcol]
    if need:
        print(f"blocked: test set {args.tests.name} has no column for {', '.join(need)}; columns seen: "
              f"{', '.join(th) or '(none)'}")
        return 2
    if not trows:
        print(f"blocked: test set {args.tests.name} has no rows")
        return 2
    tests = []
    for i, r in enumerate(trows, 1):
        tid = (r.get(tcol["test_id"]) or "").strip() if "test_id" in tcol else ""
        tests.append({"id": tid or f"row{i}", "name": (r.get(tcol["name"]) or "").strip(),
                      "variant": (r.get(tcol["variant"]) or "").strip().lower(),
                      "expected": (r.get(tcol["expected"]) or "").strip().lower(),
                      "entry": (r.get(tcol["expected_entry"]) or "").strip() if "expected_entry" in tcol else ""})
    counts = {k: sum(1 for t in tests if t["variant"] == k) for k in kinds + ["control"]}
    print(f"\nTEST SET {args.tests.name}: {len(tests)} names: " +
          ", ".join(f"{k} {counts[k]}" for k in kinds + ["control"]))
    for k in kinds:
        if counts[k] == 0:
            nv.append(f"test set has no {k} variants, so {k} matching is not tested")
    if counts["control"] == 0 and not any(t["expected"] == "miss" for t in tests):
        warns.append("test set has no expected-miss names, so false positives are not tested")

    # ---- the results
    rh, rrows, _ = read_csv(args.results)
    rcol = find_cols(rh, RESULT_ALIASES)
    if "hit" not in rcol or ("test_id" not in rcol and "name" not in rcol):
        print(f"blocked: results {args.results.name} need a test_id or name column and a hit column; "
              f"columns seen: {', '.join(rh) or '(none)'}")
        return 2
    by_id, by_name = {}, {}
    for r in rrows:
        if "test_id" in rcol and (r.get(rcol["test_id"]) or "").strip():
            by_id[(r.get(rcol["test_id"]) or "").strip()] = r
        if "name" in rcol and (r.get(rcol["name"]) or "").strip():
            by_name[(r.get(rcol["name"]) or "").strip().lower()] = r
    print(f"RESULTS {args.results.name}: {len(rrows)} rows")

    tally = {k: [0, 0] for k in kinds + ["control"]}
    used = set()
    print()
    for t in tests:
        label = f"{t['id']} ({t['variant'] or 'no variant'}) {t['name']!r}"
        if t["expected"] not in ("hit", "miss"):
            nv.append(f"{t['id']}: expected is {t['expected']!r}, not hit or miss")
            continue
        if t["expected"] == "hit" and t["entry"] and entries and t["entry"] not in entries:
            nv.append(f"{t['id']}: expected entry {t['entry']} is not on the list, so the test cannot be judged")
            continue
        r = by_id.get(t["id"]) if t["id"] in by_id else by_name.get(t["name"].lower())
        if r is None:
            nv.append(f"{t['id']}: no result row; the name was not run through screening")
            continue
        used.add(id(r))
        raw = (r.get(rcol["hit"]) or "").strip().lower()
        got = "hit" if raw in hit_words else "miss" if raw in miss_words else None
        if got is None:
            nv.append(f"{t['id']}: hit value {raw!r} is neither a hit nor a miss word (add --hit-word/--miss-word)")
            continue
        matched = (r.get(rcol["matched_entry"]) or "").strip() if "matched_entry" in rcol else ""
        if t["variant"] in tally:
            tally[t["variant"]][1] += 1
        if t["expected"] == "hit" and got == "miss":
            fails.append(f"{label}: missed hit, expected a hit"
                         + (f" on {t['entry']}" if t["entry"] else "") + ", screening returned no hit")
        elif t["expected"] == "miss" and got == "hit":
            fails.append(f"{label}: false positive, expected no hit, screening hit"
                         + (f" {matched}" if matched else ""))
        elif got == "hit" and t["entry"] and matched and matched != t["entry"]:
            fails.append(f"{label}: wrong entry, expected {t['entry']}, screening matched {matched}")
        else:
            if t["variant"] in tally:
                tally[t["variant"]][0] += 1
            print(f"  ok {label}: {got} as expected" + (f" ({matched})" if matched else ""))
    extra = [r for r in rrows if id(r) not in used]
    if extra:
        warns.append(f"{len(extra)} result row(s) match no test name")

    print("\nBY VARIANT: " + ", ".join(f"{k} {v[0]} of {v[1]} as expected" for k, v in tally.items() if v[1]))
    for w in warns:
        print(f"WARN {w}")
    for f in fails:
        print(f"FAIL {f}")
    for n in nv:
        print(f"NOT VERIFIED {n}")
    print("\nThis checks your export against your expectations and policy settings; it is not legal or compliance "
          "advice. A qualified compliance officer signs off.")
    if fails:
        short = [re.sub(r" \(.*?\) '.*?':", ":", f).split(",")[0] for f in fails]
        more = f" (and {len(nv)} not verified)" if nv else ""
        print(f"RESULT fail: {len(fails)} problem(s){more}: " + "; ".join(short)[:400])
        return 1
    if nv:
        print(f"RESULT not verified: {len(nv)} item(s): " + "; ".join(nv)[:300])
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
