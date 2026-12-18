#!/usr/bin/env python3
"""Check an Accessibility Conformance Report (VPAT-style) for completeness and form. Read-only.

  acr_check.py acr.md                         Markdown with one or more pipe tables (VPAT layout)
  acr_check.py acr.csv --wcag 2.2 --level AA  CSV, one row per success criterion
  acr_check.py acr.csv --map criterion="WCAG SC" --map status="Result" --map remarks="Notes"
  acr_check.py acr.md --statuses my-terms.json --criteria my-criteria.json

What it checks, against the WCAG version and level the report states (or --wcag and --level):
  missing     every success criterion in scope (Level A; A and AA; or A, AA and AAA) has a row
  duplicate   no criterion has more than one row
  status      each status is one of the allowed terms (references/acr-statuses.json or --statuses);
              a cell with several parts ("Web: Supports; Software: Partially Supports") is checked part by part
  remarks     every status other than Supports has a remark that explains it
  not eval.   "Not Evaluated" stands only on the levels the terms file allows (Level AAA by default);
              on an in-scope AAA criterion it leaves that criterion not verified
Warnings (do not fail): a criterion number that is not in the stated WCAG version, a level column that
disagrees with the criteria list. Rows with no WCAG number (Section 508 or EN 301 549 rows) are skipped
and counted.

It checks the report, not the product: whether the product really conforms is not tested here. The
criteria list and the status terms are written from memory and marked verified false; compare them with
the W3C and ITI sources. Not legal advice; a qualified accessibility reviewer signs off.

Version and level: read from text such as "WCAG 2.2 Level AA" or "Conformance level: AA" in the file,
unless --wcag and --level are given. If the file names several versions or levels, give the flags.
Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: criterion status remarks level.

Exit codes: 0 = pass, 1 = fail (missing, duplicate, status not allowed or empty, remark missing,
            Not Evaluated where it is not allowed),
            2 = not verified (Not Evaluated on an in-scope AAA criterion) or blocked (no file, no table,
                version or level unknown, columns it cannot map). The last line printed is the result.
"""
import argparse
import csv
import io
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
CRITERIA_FILE = HERE.parent / "references" / "wcag-criteria.json"
STATUSES_FILE = HERE.parent / "references" / "acr-statuses.json"

ALIASES = {
    "status": ["conformance_level", "conformance", "conformance_status", "status", "support_level", "support",
               "result"],
    "criterion": ["criteria", "criterion", "success_criterion", "success_criteria", "sc", "wcag_criterion",
                  "wcag_success_criterion", "wcag_sc"],
    "remarks": ["remarks_and_explanations", "remarks", "remark", "explanation", "explanations", "comments",
                "comment", "notes"],
    "level": ["level", "wcag_level", "sc_level"],
}
SC_RE = re.compile(r"(?<![\d.])([1-4]\.\d{1,2}\.\d{1,2})(?!\.?\d)")
LEVEL_IN_CELL = re.compile(r"\(\s*level\s+(AAA|AA|A)\s*\)", re.I)
SCOPE = {"A": {"A"}, "AA": {"A", "AA"}, "AAA": {"A", "AA", "AAA"}}
EMPTY_REMARK = {"", "-", "--", "—", "–", "none", "n/a", "na"}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def blocked(msg, extra=()):
    for line in extra:
        print(line)
    print(f"blocked: {msg}")
    return 2


def map_headers(headers, mapping):
    """Return canonical -> index of the column."""
    found = {}
    normed = [norm(h) for h in headers]
    for canon, actual in mapping.items():
        for i, h in enumerate(headers):
            if h.strip() == actual.strip() or normed[i] == norm(actual):
                found[canon] = i
                break
    for canon, names in ALIASES.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed.index(n) not in found.values():
                found[canon] = normed.index(n)
                break
    if "criterion" not in found:
        for i, n in enumerate(normed):
            if "criteri" in n and i not in found.values():
                found["criterion"] = i
                break
    return found


def split_md_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s)]


def md_tables(text):
    """Yield (header cells, [(line number, cells)]) for each pipe table."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].strip().startswith("|") and i + 1 < len(lines) and \
                re.fullmatch(r"\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?", lines[i + 1].strip()):
            header = split_md_row(lines[i])
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                rows.append((j + 1, split_md_row(lines[j])))
                j += 1
            yield header, rows
            i = j
        else:
            i += 1


def read_rows(path, text, mapping):
    """Return (rows, headers seen). Each row: (where, criterion, status, remarks, level)."""
    tables = []
    if path.suffix.lower() in (".csv", ".tsv"):
        dialect = "excel-tab" if path.suffix.lower() == ".tsv" else "excel"
        data = list(csv.reader(io.StringIO(text), dialect=dialect))
        data = [r for r in data if any(c.strip() for c in r)]
        if data:
            tables.append((data[0], [(n, r) for n, r in enumerate(data[1:], 2)], "row"))
    else:
        tables = [(h, rows, "line") for h, rows in md_tables(text)]
    out, seen = [], []
    for header, rows, unit in tables:
        cols = map_headers(header, mapping)
        seen.append(" | ".join(header))
        if "criterion" not in cols or "status" not in cols:
            continue

        def cell(r, c):
            return r[cols[c]].strip() if c in cols and cols[c] < len(r) else ""
        for n, r in rows:
            out.append((f"{unit} {n}", cell(r, "criterion"), cell(r, "status"), cell(r, "remarks"), cell(r, "level")))
    return out, seen, bool(tables)


def detect(text):
    versions, levels = set(), set()
    for m in re.finditer(r"WCAG\s*((?:2\.[0-9x](?:\s*(?:,|and|&|/|or)\s*)?)+)", text, re.I):
        versions |= set(re.findall(r"2\.[0-9]", m.group(1)))
    for m in re.finditer(r"WCAG\s*2\.[0-9]\s*(?:Level\s*)?(AAA|AA|A)\b", text):
        levels.add(m.group(1))
    for m in re.finditer(r"(?:target|conformance|claimed|stated)[ \t]+level[ \t]*[:=]?[ \t]*(AAA|AA|A)\b", text, re.I):
        levels.add(m.group(1).upper())
    return versions, levels


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("acr", type=pathlib.Path, help="the report: .md (pipe tables) or .csv")
    ap.add_argument("--wcag", choices=["2.0", "2.1", "2.2"], help="WCAG version the report claims")
    ap.add_argument("--level", choices=["A", "AA", "AAA"], help="conformance level the report covers")
    ap.add_argument("--criteria", type=pathlib.Path, default=CRITERIA_FILE, help="criteria list JSON")
    ap.add_argument("--statuses", type=pathlib.Path, default=STATUSES_FILE, help="allowed status terms JSON")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER",
                    help="name a column: criterion, status, remarks or level")
    args = ap.parse_args()

    mapping = {}
    for m in args.map:
        canon, _, header = m.partition("=")
        if canon not in ALIASES or not header:
            return blocked(f"--map {m!r}: {canon!r} is not a canonical name (criterion, status, remarks, level)")
        mapping[canon] = header
    if not args.acr.exists():
        return blocked(f"{args.acr} does not exist")
    if args.acr.is_dir():
        return blocked(f"{args.acr} is a folder; give the report file")
    try:
        text = args.acr.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return blocked(f"cannot read {args.acr}: {exc}")
    try:
        crit_data = json.loads(args.criteria.read_text(encoding="utf-8"))
        terms = json.loads(args.statuses.read_text(encoding="utf-8"))
        allowed = terms["statuses"]["value"]
        no_remark = {s.lower() for s in terms.get("no_remarks_needed", {}).get("value", ["Supports"])}
        ne_levels = set(terms.get("not_evaluated_levels", {}).get("value", ["AAA"]))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return blocked(f"cannot read the criteria or statuses file: {exc}")
    allowed_map = {re.sub(r"\s+", " ", s).strip().lower(): s for s in allowed}

    rows, seen, any_table = read_rows(args.acr, text, mapping)
    if not text.strip():
        return blocked(f"{args.acr} is empty")
    if not rows:
        extra = [f"columns seen: {s}" for s in seen] or ["no table found (Markdown needs pipe tables, CSV a header row)"]
        return blocked("no table with a criterion column and a status column; name them with "
                       "--map criterion=\"...\" --map status=\"...\"", extra)

    versions, levels = detect(text)
    version = args.wcag
    if not version:
        if len(versions) == 1:
            version = versions.pop()
        elif not versions:
            return blocked("the report does not say which WCAG version it covers; give --wcag 2.1 or --wcag 2.2")
        else:
            return blocked(f"the report names WCAG {', '.join(sorted(versions))}; say which one is checked with --wcag")
    level = args.level
    if not level:
        if len(levels) == 1:
            level = levels.pop()
        elif not levels:
            return blocked("the report does not state its conformance level; give --level A, AA or AAA")
        else:
            return blocked(f"the report names levels {', '.join(sorted(levels))}; say which one is checked with --level")
    vdata = crit_data.get("versions", {}).get(version)
    if not vdata:
        return blocked(f"WCAG {version} is not in {args.criteria.name}; this skill checks WCAG 2.1 and 2.2 "
                       "(pass --criteria with a list for another version)")
    ref = {e["id"]: e for e in vdata["value"]}
    others = {v: {e["id"] for e in d["value"]} for v, d in crit_data.get("versions", {}).items() if v != version}
    scope = SCOPE[level]
    in_scope = [e for e in vdata["value"] if e["level"] in scope]

    print(f"checked: {args.acr.name}, WCAG {version} Level {level}: {len(in_scope)} criteria in scope, "
          f"{len(rows)} table rows read")
    fails, unverified, warns, info = [], [], [], []
    by_id, skipped, beyond = {}, [], []
    for where, crit, status, remarks, lvl_cell in rows:
        m = SC_RE.search(crit)
        if not m:
            if crit or status:
                skipped.append(f"{where}: {crit[:40] or '(empty)'}")
            continue
        sc = m.group(1)
        by_id.setdefault(sc, []).append(where)
        entry = ref.get(sc)
        tag = f"{sc} ({where})"
        if entry is None:
            hit = [v for v, ids in others.items() if sc in ids]
            warns.append(f"{tag}: not a WCAG {version} success criterion"
                         + (f" (it is in WCAG {', '.join(hit)})" if hit else ""))
        else:
            stated = lvl_cell.strip().upper() if lvl_cell.strip() else None
            if not stated:
                lm = LEVEL_IN_CELL.search(crit)
                stated = lm.group(1).upper() if lm else None
            if stated and stated not in ("A", "AA", "AAA"):
                m2 = re.search(r"\b(AAA|AA|A)\b", stated)
                stated = m2.group(1) if m2 else None
            if stated and stated != entry["level"]:
                warns.append(f"{tag}: the report says Level {stated}, the criteria list says Level {entry['level']}")
            if entry["level"] not in scope:
                beyond.append(sc)
        parts = [p for p in re.split(r"<br\s*/?>|;|\n", status, flags=re.I)]
        parts = [re.sub(r"^.*:\s*", "", p).strip() for p in parts]
        parts = [re.sub(r"\s+", " ", p) for p in parts if p]
        if not parts:
            fails.append(f"{tag}: no conformance status")
            continue
        needs_remark = False
        for p in parts:
            key = p.lower()
            if key not in allowed_map:
                fails.append(f"{tag}: status '{p}' is not one of: {', '.join(allowed)}")
                needs_remark = True
                continue
            if key not in no_remark:
                needs_remark = True
            if key == "not evaluated" and entry is not None:
                if entry["level"] not in ne_levels:
                    fails.append(f"{tag}: 'Not Evaluated' on a Level {entry['level']} criterion; the terms allow it "
                                 f"only on Level {', '.join(sorted(ne_levels))}")
                elif entry["level"] in scope:
                    unverified.append(f"{tag}: Not Evaluated, so Level {level} conformance for it is not shown")
        if needs_remark and remarks.strip().lower() in EMPTY_REMARK:
            fails.append(f"{tag}: status '{status}' has no remark explaining it")

    for sc, wheres in by_id.items():
        if len(wheres) > 1:
            fails.append(f"{sc}: listed {len(wheres)} times ({', '.join(wheres)})")
    missing = [e for e in in_scope if e["id"] not in by_id]
    for e in missing:
        fails.append(f"missing {e['id']} {e['name']} (Level {e['level']})")

    present = len(in_scope) - len(missing)
    print(f"criteria in scope with a row: {present} of {len(in_scope)}")
    if beyond:
        info.append(f"{len(beyond)} criteria listed beyond Level {level} (checked for status and remarks only)")
    if skipped:
        info.append(f"{len(skipped)} rows without a WCAG criterion number skipped: " + "; ".join(skipped[:5])
                    + (" ..." if len(skipped) > 5 else ""))
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    for name, data in (("criteria list", vdata), ("status terms", terms.get("statuses", {}))):
        if not data.get("verified", False):
            print(f"note: {name} is marked verified false (from memory, checked {data.get('checked', '?')}); "
                  "compare with the W3C or ITI source")
    print("note: this checks the report's completeness and form, not whether the product conforms; "
          "not legal advice")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} criteria not evaluated at the stated level")
        return 2
    print(f"RESULT pass: all {len(in_scope)} WCAG {version} Level {level} criteria listed once, "
          "statuses allowed, remarks given")
    return 0


if __name__ == "__main__":
    sys.exit(main())
