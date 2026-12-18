#!/usr/bin/env python3
"""Check that each SOC 2 or ISO 27001 control in a control list has evidence files that exist and are current. Read-only.

  control_evidence.py controls.csv                           evidence paths relative to the list's folder
  control_evidence.py controls.csv --root evidence/ --as-of 2026-12-10
  control_evidence.py controls.json --grace 14 --out report.csv
  control_evidence.py controls.csv --map control_id="Ref" --map evidence="Files"

The control list is a CSV (one row per control) or a JSON list of objects. Columns are found by common names;
--map canonical=header (repeatable) names a column the script missed. Canonical names:
  control_id   the control's id (CC6.1, A.5.15, AC-01)                         required
  frequency    how often evidence is collected: daily weekly monthly quarterly
               semiannual annual, or a number of days ("90", "90d")          required for the age check
  evidence     one or more paths, separated by ";" or "|", relative to --root  a folder counts as its files
  evidence_date  optional date the evidence was collected (YYYY-MM-DD), used when a file name has no date
  framework title owner applicable   optional; applicable = no / n/a / excluded skips the control (listed)

What it checks, per control:
  linked      at least one evidence path is given                                    FAIL if none
  exists      every path exists under --root (a folder is read with its subfolders)  FAIL per missing path
  not empty   every file has content (a 0-byte file is not evidence)                 FAIL per empty file
  dated       each file's date: from its name (2026-11-30, 20261130, 2026-11), else
              the evidence_date column, else the file's modified time only with
              --use-mtime                                                            NOT VERIFIED if no date
  current     each linked path is within the frequency (+ --grace days) of --as-of;
              a linked folder counts by its newest dated file                        FAIL if stale
  not future  no evidence dated after --as-of                                        FAIL
  frequency   a known word or a number of days                                       NOT VERIFIED if unknown
  unique      each control id appears once                                           FAIL on duplicates
  id format   matches a SOC 2 (2017 TSC) or ISO/IEC 27001:2022 Annex A pattern from
              references/frameworks.json                                             warning only

It checks that evidence files exist and are recent. It does not judge whether a file proves the control works,
and it does not map controls between frameworks. Not audit, legal or professional advice: a qualified person
(your auditor or compliance lead) signs off.

--out writes a new CSV report (one row per control) and refuses to overwrite an existing file.

Exit codes: 0 = pass, 1 = fail (missing, empty, stale or future-dated evidence, no evidence linked, duplicate id),
            2 = not verified (a control with an unknown frequency or undated evidence) or blocked (no control
                list, no controls, no control id column). The last line printed is the result.
"""
import argparse
import calendar
import csv
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
FREQ_FILE = HERE.parent / "references" / "frequencies.json"
FRAME_FILE = HERE.parent / "references" / "frameworks.json"

ALIASES = {
    "control_id": ["control_id", "control", "id", "control_ref", "ref", "control_no", "control_number"],
    "framework": ["framework", "standard", "criteria"],
    "title": ["title", "name", "control_name", "description"],
    "frequency": ["frequency", "freq", "cadence", "review_frequency", "collection_frequency", "period"],
    "evidence": ["evidence", "evidence_files", "evidence_paths", "evidence_file", "files", "artifacts", "artefacts"],
    "evidence_date": ["evidence_date", "collected", "collected_on", "last_collected", "date_collected", "as_of"],
    "owner": ["owner", "control_owner"],
    "applicable": ["applicable", "in_scope", "status", "scope"],
}
SKIP_WORDS = {"no", "n/a", "na", "not applicable", "excluded", "out of scope", "false"}

DATE_FULL = re.compile(r"(?<!\d)(20\d\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?!\d)")
DATE_MONTH = re.compile(r"(?<!\d)(20\d\d)[-_.](0[1-9]|1[0-2])(?![-_.]?\d)")


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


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


def parse_date(text):
    s = str(text or "").strip()
    if not s:
        return None
    try:
        return datetime.date.fromisoformat(s[:10])
    except ValueError:
        raise ValueError(s)


def date_from_name(name):
    """Date in a file name. YYYY-MM alone means the first day of that month (the oldest it could be)."""
    m = DATE_FULL.search(name)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), "file name"
        except ValueError:
            pass
    m = DATE_MONTH.search(name)
    if m:
        return datetime.date(int(m.group(1)), int(m.group(2)), 1), "file name (month only, first day used)"
    return None, ""


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_frequencies():
    data = load_json(FREQ_FILE) or {}
    table = {}
    for word, entry in (data.get("frequencies") or {}).items():
        days = entry.get("value") if isinstance(entry, dict) else entry
        for alias in [word] + list(entry.get("aliases", []) if isinstance(entry, dict) else []):
            table[alias.lower()] = int(days)
    return table


def frequency_days(text, table):
    s = str(text or "").strip().lower()
    if not s:
        return None
    if s in table:
        return table[s]
    m = re.fullmatch(r"(\d+)\s*(d|day|days)?", s)
    if m and int(m.group(1)) > 0:
        return int(m.group(1))
    return None


def read_controls(path, mapping):
    if path.suffix.lower() == ".json":
        data = load_json(path)
        if data is None:
            return None, [], {}, "not valid JSON"
        items = data.get("controls", data) if isinstance(data, dict) else data
        if not isinstance(items, list):
            return None, [], {}, "JSON is not a list of controls (or {\"controls\": [...]})"
        headers = []
        for it in items:
            if isinstance(it, dict):
                headers += [k for k in it if k not in headers]
        rows = []
        for i, it in enumerate(items, 1):
            if not isinstance(it, dict):
                continue
            row = {}
            for k, v in it.items():
                if isinstance(v, list):
                    v = ";".join(str(x) for x in v)
                row[k] = "" if v is None else str(v)
            row["_where"] = f"item {i}"
            rows.append(row)
    else:
        try:
            with open(path, newline="", encoding="utf-8-sig") as fh:
                reader = csv.DictReader(fh)
                headers = reader.fieldnames or []
                rows = []
                for i, row in enumerate(reader, 2):
                    row = {k: (v or "") for k, v in row.items() if k is not None}
                    row["_where"] = f"row {i}"
                    rows.append(row)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            return None, [], {}, f"cannot read it ({exc})"
    return rows, headers, map_headers(headers, mapping), ""


def files_of(path):
    if path.is_dir():
        return sorted(p for p in path.rglob("*")
                      if p.is_file() and not any(part.startswith(".") for part in p.relative_to(path).parts))
    return [path]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("controls", type=pathlib.Path, help="control list: .csv or .json")
    ap.add_argument("--root", type=pathlib.Path, help="folder evidence paths are relative to (default: the list's folder)")
    ap.add_argument("--as-of", help="date the evidence must be current on, YYYY-MM-DD (default: today)")
    ap.add_argument("--grace", type=int, default=0, help="extra days allowed past the frequency (default 0)")
    ap.add_argument("--use-mtime", action="store_true",
                    help="date undated files by their modified time (weak: copying a file changes it)")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column the script missed")
    ap.add_argument("--out", type=pathlib.Path, help="write a new CSV report here; refuses to overwrite")
    args = ap.parse_args()

    mapping = {}
    for item in args.map:
        canon, _, actual = item.partition("=")
        if canon not in ALIASES or not actual:
            print(f"--map {item}: '{canon}' is not a canonical name ({', '.join(ALIASES)})")
            print("blocked: fix the --map argument")
            return 2

    if args.out and args.out.exists():
        print(f"--out {args.out} already exists; this script never overwrites a file")
        print("blocked: give --out a new file name")
        return 2
    if not args.controls.exists():
        print(f"control list {args.controls} does not exist")
        print("blocked: give the path of the control list (.csv or .json)")
        return 2
    if args.controls.is_dir():
        print(f"{args.controls} is a folder; give the control list file itself")
        print("blocked: no control list file")
        return 2
    for item in args.map:
        canon, _, actual = item.partition("=")
        mapping[canon] = actual

    if args.as_of:
        try:
            as_of = datetime.date.fromisoformat(args.as_of)
        except ValueError:
            print(f"--as-of {args.as_of} is not YYYY-MM-DD")
            print("blocked: give --as-of as YYYY-MM-DD")
            return 2
    else:
        as_of = datetime.date.today()
    if args.grace < 0:
        print("--grace cannot be negative")
        print("blocked: give --grace 0 or more")
        return 2

    root = (args.root or args.controls.resolve().parent).resolve()
    if not root.is_dir():
        print(f"evidence root {root} is not a folder")
        print("blocked: give --root as the folder that holds the evidence")
        return 2

    rows, headers, cols, err = read_controls(args.controls, mapping)
    if rows is None:
        print(f"control list {args.controls.name}: {err}")
        print("blocked: the control list cannot be read")
        return 2
    if "control_id" not in cols:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print('no control id column; name it with --map control_id="<header>"')
        print("blocked: no control id column")
        return 2
    rows = [r for r in rows if (r.get(cols["control_id"]) or "").strip()]
    if not rows:
        print(f"control list {args.controls.name} has no controls with an id")
        print("blocked: no controls found")
        return 2

    freq_table = load_frequencies()
    frames = load_json(FRAME_FILE) or {}
    patterns = [(k, re.compile(v["value"])) for k, v in (frames.get("id_patterns") or {}).items()
                if isinstance(v, dict) and v.get("value")]

    get = lambda row, c: (row.get(cols[c]) or "").strip() if c in cols else ""
    print(f"control-evidence: {args.controls.name}, {len(rows)} controls, evidence root {root}")
    print(f"as of {as_of}, grace {args.grace} days; frequencies from references/frequencies.json (not verified, set per your policy)")
    print("columns used: " + ", ".join(f"{c}={cols[c]}" for c in cols))
    if "evidence" not in cols:
        print("no evidence column found: every control counts as having no evidence linked (use --map evidence=...)")

    fails, nvs, warns, skipped, report = [], [], [], [], []
    seen = {}
    for row in rows:
        cid = get(row, "control_id")
        where = row["_where"]
        if cid in seen:
            fails.append(f"{cid}: duplicate control id ({seen[cid]} and {where})")
            continue
        seen[cid] = where
        if get(row, "applicable").lower() in SKIP_WORDS:
            skipped.append(cid)
            report.append([cid, "skipped", "", "", "marked not applicable"])
            continue
        if patterns and not any(p.fullmatch(cid) for _, p in patterns):
            warns.append(f"{cid}: id matches no SOC 2 or ISO 27001:2022 pattern in references/frameworks.json")

        problems, unknowns = [], []
        days = frequency_days(get(row, "frequency"), freq_table)
        if days is None:
            unknowns.append(f"frequency '{get(row, 'frequency') or '(empty)'}' is not known; give a word from "
                            "references/frequencies.json or a number of days")
        paths = [p.strip() for p in re.split(r"[;|\n]", get(row, "evidence")) if p.strip()]
        row_date = None
        if get(row, "evidence_date"):
            try:
                row_date = parse_date(get(row, "evidence_date"))
            except ValueError:
                unknowns.append(f"evidence_date '{get(row, 'evidence_date')}' is not YYYY-MM-DD")
        if not paths:
            problems.append("no evidence linked")
        dated = []
        for rel in paths:
            target = (root / rel).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                unknowns.append(f"{rel} points outside the evidence root; not read")
                continue
            if not target.exists():
                problems.append(f"missing evidence file {rel}")
                continue
            members = files_of(target)
            if not members:
                problems.append(f"evidence folder {rel} is empty")
                continue
            path_dated, path_undated = [], []
            for f in members:
                shown = str(f.relative_to(root))
                if f.stat().st_size == 0:
                    problems.append(f"empty evidence file {shown} (0 bytes)")
                    continue
                d, how = date_from_name(f.name)
                if d is None and row_date:
                    d, how = row_date, "evidence_date column"
                if d is None and args.use_mtime:
                    d, how = datetime.date.fromtimestamp(f.stat().st_mtime), "modified time (weak)"
                if d is None:
                    path_undated.append(shown)
                    continue
                if d > as_of:
                    problems.append(f"{shown} is dated {d}, after {as_of}")
                    continue
                path_dated.append((d, shown, how))
            newest_here = max(path_dated) if path_dated else None
            current_here = (newest_here is not None and days is not None
                            and (as_of - newest_here[0]).days <= days + args.grace)
            # An undated file in a folder whose newest dated file is already current cannot change the result.
            if path_undated and current_here and target.is_dir():
                print(f"  note {cid}: {len(path_undated)} undated file(s) in {rel} ignored; a dated file there is current")
            else:
                unknowns += [f"{u} has no date (none in the name, no evidence_date, --use-mtime not set)"
                             for u in path_undated]
            if not path_dated:
                continue
            # Each linked path must be current; a folder counts by its newest file (its latest collection).
            d, shown, how = newest_here
            dated.append((d, shown, how))
            if days is not None:
                age = (as_of - d).days
                limit = days + args.grace
                if age > limit:
                    problems.append(f"stale: {shown} is dated {d} ({how}), {age} days old; "
                                    f"limit {limit} days ({get(row, 'frequency')})")
                else:
                    print(f"  ok   {cid}: {shown} dated {d} ({how}), {age} of {limit} days")
        newest = max(dated) if dated else None
        state = "fail" if problems else ("not verified" if unknowns or (paths and not dated) else "pass")
        if problems:
            fails += [f"{cid}: {p}" for p in problems]
        if unknowns:
            nvs += [f"{cid}: {u}" for u in unknowns]
        elif paths and not dated and not problems:
            nvs.append(f"{cid}: no dated evidence to check the age against")
        report.append([cid, state, str(newest[0]) if newest else "", newest[1] if newest else "",
                       "; ".join(problems + unknowns)])

    for f in fails:
        print(f"FAIL {f}")
    for n in nvs:
        print(f"NOT VERIFIED {n}")
    for w in warns:
        print(f"warn {w}")
    if skipped:
        print(f"skipped as not applicable: {', '.join(skipped)}")
    checked = len(report) - len(skipped)
    print(f"checked {checked} controls: {sum(1 for r in report if r[1] == 'pass')} current, "
          f"{sum(1 for r in report if r[1] == 'fail')} failing, {sum(1 for r in report if r[1] == 'not verified')} not verified")
    print("This checks existence and dates only, not whether the evidence proves the control. Not audit advice; "
          "a qualified person signs off.")

    if args.out:
        try:
            with open(args.out, "x", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["control_id", "state", "newest_evidence_date", "newest_evidence", "findings"])
                w.writerows(report)
            print(f"report written to {args.out}")
        except OSError as exc:
            print(f"could not write {args.out}: {exc}")
            print("blocked: the report file could not be written; give --out a writable new path")
            return 2

    if fails:
        bad = sorted({f.split(":", 1)[0] for f in fails})
        print(f"RESULT fail: {len(bad)} controls with missing, empty, stale or future evidence: {', '.join(bad)}")
        return 1
    if nvs:
        unk = sorted({n.split(":", 1)[0] for n in nvs})
        print(f"RESULT not verified: {', '.join(unk)} (unknown frequency, undated or unreadable evidence)")
        return 2
    print(f"RESULT pass: {checked} controls have current evidence" if checked else "RESULT pass: every control is marked not applicable")
    return 0


if __name__ == "__main__":
    sys.exit(main())
