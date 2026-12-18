#!/usr/bin/env python3
"""Scan data files and logs for HIPAA Safe Harbor identifiers before they are shared. Read-only.

  phi_scan.py export.csv                          one file
  phi_scan.py share/                              every file in a folder, recursively
  phi_scan.py share/ app.log --as-of 2026-12-10   several paths
  phi_scan.py export.csv --allow-column study_id  a column the user reviewed and accepts (repeatable)
  phi_scan.py export.csv --report findings.json   also write the findings to a NEW file (refuses to overwrite)

What it reads:
  .csv .tsv           by column name (a column called dob, patient_name, zip ...) and by value pattern in every cell
  .json .jsonl .ndjson  keys act as column names; every string value is checked by pattern
  .txt .log           line by line: value patterns, and labels such as "mrn=", "dob:", "name=" with a value after them
Any other file type (.xlsx, .pdf, .parquet, images) is listed as not verified: it was not read.

What it looks for (rules in references/identifiers.json, from 45 CFR 164.514(b)(2), unverified copy):
  names, street addresses and places below state, ZIP codes (5-digit, or a restricted 3-digit prefix),
  dates more exact than the year, ages over 89, phone and fax, email, SSN, medical record numbers,
  health plan and account numbers, licence, vehicle and device ids, URLs, IP addresses, biometrics and photos.
A column found by name counts only when it has values. A date column holding years only passes, unless the year
makes the person older than 89 on --as-of (birth columns only). Timestamps in logs are not flagged unless labelled
as a birth, admission, discharge or death date. Names inside free text are NOT found: only by column name or a
label like "name=". Item (R), "any other unique identifying number", is not detectable by pattern.

It never prints a full value: samples are shown as their shape (letters as x or X, digits as 9).
This is a pattern scan, not a de-identification certificate and not legal advice; a privacy officer or other
qualified person signs off before data is shared.

Exit codes: 0 = pass (no identifier found by these rules), 1 = fail (at least one finding),
            2 = not verified (some files could not be read, nothing found in the rest)
                or blocked (no path, nothing to scan, unreadable rules, report file exists).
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
RULES = HERE.parent / "references" / "identifiers.json"
TABLE = {".csv": ",", ".tsv": "\t"}
JSONS = {".json", ".jsonl", ".ndjson"}
TEXTS = {".txt", ".log"}
YEAR = re.compile(r"^\s*(\d{4})\s*$")
csv.field_size_limit(10 ** 8)


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def shape(value):
    """The value's shape only: letters become x/X, digits 9; never the value itself."""
    s = re.sub(r"[A-Z]", "X", re.sub(r"[a-z]", "x", re.sub(r"\d", "9", str(value).strip())))
    return s if len(s) <= 24 else s[:24] + "..."


class Scan:
    def __init__(self, rules, allow, as_of):
        self.cats = rules["categories"]
        for c in self.cats:
            c["_col"] = re.compile(c["column_names"]) if c.get("column_names") else None
            c["_val"] = re.compile(c["value_pattern"]) if c.get("value_pattern") else None
            c["_lab"] = re.compile(c["label_pattern"]) if c.get("label_pattern") else None
        self.age_limit = int(rules["age_limit"]["value"])
        self.zip3 = set(rules["restricted_zip3"]["value"])
        self.allow = {norm(a) for a in allow}
        self.as_of = as_of
        self.findings = {}   # (file, where, cat id, how) -> {"rows": [], "sample": str, "label": str}
        self.unread, self.warn, self.allowed_seen = [], [], set()
        self.files = self.rows = self.lines = 0

    def add(self, file, where, cat, how, pos, value):
        key = (file, where, cat["id"], how)
        f = self.findings.setdefault(key, {"rows": [], "count": 0, "sample": shape(value), "label": cat["label"],
                                           "item": cat["item"]})
        f["count"] += 1
        if len(f["rows"]) < 8 and pos not in f["rows"]:
            f["rows"].append(pos)

    # ---- column / key values -------------------------------------------------
    def column_hit(self, header, value):
        """Category matched by the column name that this value really is (None if the value is fine)."""
        h = norm(header)
        for c in self.cats:
            if not c["_col"] or not c["_col"].match(h):
                continue
            v = value.strip()
            kind = c["kind"]
            if kind == "any":
                return c
            if kind == "zip":
                digits = re.sub(r"\D", "", v)
                if len(digits) >= 4 or (len(digits) == 3 and digits in self.zip3):
                    return c
                return None
            if kind == "age":
                m = re.match(r"^\s*(\d{1,3})(?:\.\d+)?\s*$", v)
                if m and int(m.group(1)) > self.age_limit:
                    return c
                return None
            if kind == "date":
                y = YEAR.match(v)
                if y:
                    born = re.search(r"birth|dob|d_o_b|birthday", h)
                    if born and self.as_of.year - int(y.group(1)) > self.age_limit:
                        return dict(c, label=f"birth year that makes the person over {self.age_limit}")
                    return None
                if re.fullmatch(r"\d{1,3}", v):
                    return None
                return c
        return None

    def check_value(self, file, header, value, pos):
        if value is None:
            return
        value = str(value)
        if not value.strip():
            return
        if header is not None and norm(header) in self.allow:
            self.allowed_seen.add(norm(header))
            return
        where = f'column "{header}"' if header is not None else "value"
        c = self.column_hit(header, value) if header is not None else None
        if c:
            self.add(file, where, c, "by column name", pos, value)
            return
        for c in self.cats:
            if c["_val"]:
                m = c["_val"].search(value)
                if m:
                    self.add(file, where, c, "by value", pos, m.group(0))
                    return

    # ---- file types -----------------------------------------------------------
    def table(self, path, label):
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.reader(fh, delimiter=TABLE[path.suffix.lower()])
            head = next(reader, None)
            if not head:
                self.unread.append((label, "empty, no header row"))
                return
            long_text = {}
            for n, row in enumerate(reader, 2):
                self.rows += 1
                for h, v in zip(head, row):
                    self.check_value(label, h, v, f"row {n}")
                    if len(v) > 40 and " " in v:
                        long_text[h] = long_text.get(h, 0) + 1
            for h in long_text:
                if norm(h) not in self.allow:
                    self.warn.append(f'{label} column "{h}": free text; names inside it are not found by pattern, read it before sharing')

    def walk(self, obj, label, path, pos):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, (dict, list)):
                    self.walk(v, label, f"{path}.{k}" if path else str(k), pos)
                elif v is not None and not isinstance(v, bool):
                    self.check_value(label, k, str(v), pos)
        elif isinstance(obj, list):
            for item in obj:
                self.walk(item, label, path, pos)
        elif isinstance(obj, str):
            self.check_value(label, None, obj, pos)

    def jsonfile(self, path, label):
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".json":
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                self.unread.append((label, f"not valid JSON ({exc.msg}, line {exc.lineno})"))
                return
            items = data if isinstance(data, list) else [data]
            for i, item in enumerate(items, 1):
                self.rows += 1
                self.walk(item, label, "", f"item {i}" if isinstance(data, list) else "document")
            return
        bad = 0
        for n, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                bad += 1
                self.textline(label, line, n)
                continue
            self.rows += 1
            self.walk(item, label, "", f"line {n}")
        if bad:
            self.warn.append(f"{label}: {bad} lines were not JSON and were scanned as text")

    def textline(self, label, line, n):
        self.lines += 1
        hit = set()
        for c in self.cats:
            if c["_lab"]:
                m = c["_lab"].search(line)
                if m and c["id"] not in hit:
                    val = m.group(1)
                    if c["kind"] == "date" and YEAR.match(val):
                        continue
                    self.add(label, "text", c, "by label", f"line {n}", val)
                    hit.add(c["id"])
        for c in self.cats:
            if c["_val"] and c["id"] not in hit and c["kind"] != "date":
                m = c["_val"].search(line)
                if m:
                    self.add(label, "text", c, "by value", f"line {n}", m.group(0))
                    hit.add(c["id"])

    def textfile(self, path, label):
        with open(path, encoding="utf-8") as fh:
            for n, line in enumerate(fh, 1):
                self.textline(label, line.rstrip("\n"), n)

    def file(self, path, label):
        ext = path.suffix.lower()
        if ext not in TABLE and ext not in JSONS and ext not in TEXTS:
            self.unread.append((label, f"type {ext or '(none)'} is not read; export it to CSV or text first"))
            return
        try:
            if ext in TABLE:
                self.table(path, label)
            elif ext in JSONS:
                self.jsonfile(path, label)
            else:
                self.textfile(path, label)
            self.files += 1
        except UnicodeDecodeError:
            self.unread.append((label, "not UTF-8 text (binary or another encoding)"))
        except (OSError, csv.Error) as exc:
            self.unread.append((label, f"could not be read ({exc})"))


def collect(paths):
    out = []
    for p in paths:
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and not any(part.startswith(".") for part in f.relative_to(p).parts):
                    out.append((f, str(f.relative_to(p.parent))))
        elif p.is_file():
            out.append((p, p.name))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", type=pathlib.Path, help="files or folders to scan")
    ap.add_argument("--rules", type=pathlib.Path, default=RULES, help="rules file (default: references/identifiers.json)")
    ap.add_argument("--allow-column", action="append", default=[], metavar="NAME",
                    help="a column or key the user reviewed and accepts; listed in the report (repeatable)")
    ap.add_argument("--as-of", default=None, help="date for the age-over-89 check on birth years (YYYY-MM-DD, default today)")
    ap.add_argument("--report", type=pathlib.Path, help="also write findings as JSON to this NEW file")
    args = ap.parse_args()

    if args.report and args.report.exists():
        print(f"blocked: {args.report} exists; pick a new file name for the report")
        return 2
    try:
        rules = json.loads(args.rules.read_text(encoding="utf-8"))
        as_of = datetime.date.fromisoformat(args.as_of) if args.as_of else datetime.date.today()
        scan = Scan(rules, args.allow_column, as_of)
    except (OSError, ValueError, KeyError, re.error) as exc:
        print(f"blocked: rules or arguments unreadable ({exc})")
        return 2
    missing = [str(p) for p in args.paths if not p.exists()]
    if missing:
        print(f"blocked: not found: {', '.join(missing)}")
        return 2
    files = collect(args.paths)
    if not files:
        print("blocked: no files to scan in the paths given")
        return 2

    rs = rules["rule_set"]
    print(f"phi-scan: rules {rs['value']} ({'verified' if rs.get('verified') else 'unverified copy'}, checked {rs['checked']})")
    print(f"categories: {len(scan.cats)}; age limit {scan.age_limit}; as of {as_of}")
    for path, label in files:
        scan.file(path, label)
    print(f"read {scan.files} of {len(files)} files: {scan.rows} rows or records, {scan.lines} text lines")

    for (file, where, cid, how), f in sorted(scan.findings.items()):
        more = f" and {f['count'] - len(f['rows'])} more" if f["count"] > len(f["rows"]) else ""
        print(f"FAIL {file} {where}: {f['label']} {how} [{f['item']}], {f['count']} hit(s) at "
              f"{', '.join(f['rows'])}{more}; shape {f['sample']}")
    for label, why in scan.unread:
        print(f"NOT VERIFIED {label}: {why}")
    for w in scan.warn:
        print(f"WARN {w}")
    for a in sorted(scan.allowed_seen):
        print(f"ALLOWED column \"{a}\" was skipped at the user's request")
    print("not checked by pattern: names in free text, item (R) other unique identifying numbers")

    if args.report:
        data = {"as_of": str(as_of), "rules": rs, "findings": [
            {"file": k[0], "where": k[1], "category": k[2], "how": k[3], "count": v["count"], "at": v["rows"],
             "shape": v["sample"]} for k, v in sorted(scan.findings.items())],
            "not_verified": [{"file": a, "why": b} for a, b in scan.unread]}
        with open(args.report, "x", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        print(f"report written to {args.report} (shapes only, no values)")

    files_hit = len({k[0] for k in scan.findings})
    if scan.findings:
        print(f"RESULT fail: {len(scan.findings)} identifier finding(s) in {files_hit} file(s)")
        return 1
    if scan.unread:
        print(f"RESULT not verified: {len(scan.unread)} file(s) not read; no identifiers in the {scan.files} read")
        return 2
    if scan.files == 0:
        print("blocked: no readable files")
        return 2
    print(f"RESULT pass: no Safe Harbor identifiers found by these rules in {scan.files} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
