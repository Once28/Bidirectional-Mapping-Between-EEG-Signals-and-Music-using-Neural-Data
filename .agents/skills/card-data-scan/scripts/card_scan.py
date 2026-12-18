#!/usr/bin/env python3
"""Scan code, logs and data files for card numbers (PANs) and card verification codes (CVV, CVC). Read-only.

  card_scan.py <file or folder> [more ...]
  card_scan.py src/ logs/ exports/ --exclude "*/fixtures/*" --fail-on-test
  card_scan.py . --out .mstack/card-scan.json        writes a NEW report file; refuses to overwrite

What it checks, line by line in every text file under the paths:
  PAN          a run of 13-19 digits (single spaces or dashes allowed between groups) that passes the Luhn check
               and starts with a prefix in references/card-prefixes.json, of a length that network uses.
               Known public test numbers (references/test-cards.json) are listed apart as TEST, not as failures,
               unless --fail-on-test is given.
  MASK         a masked number (411111******1111, **** **** **** 1234, XXXX-1234) is allowed and counted; one that
               shows more than the first 6 and last 4 digits fails.
  CVV value    a CVV-like field name (cvv, cvc, cvv2, security_code ... in references/rules.json) with a 3-4 digit
               value: cvv=123, "cvc": "4321", <cvv>123</cvv>, or a CSV column with that name holding digits.
               In a file whose only card numbers are test cards, it is listed as TEST.
  CVV logged   a log or print call on a line that names a CVV-like field.
  CVV stored   a CVV-like column in a .sql or .prisma schema, or an ORM column/field named like one.

Never prints a full card number or a CVV value: numbers are shown as first 6 + stars + last 4, CVVs as ***.
Skipped and listed: .git, node_modules, virtualenvs, __pycache__, .mstack; images, fonts, audio and video.
Not scanned and reported as NOT VERIFIED: PDFs, spreadsheets, archives, databases, files with NUL bytes
(binary or UTF-16) and files over --max-bytes. Those can hold card data; export them to text and scan again.

The prefix list and test-card list are small example sets written from memory (verified false); the rule numbers
are PCI DSS v4.0.1 as remembered, not read in the standard. This is a pattern scan, not a PCI assessment and not
compliance advice; a qualified security assessor signs off.

Exit codes: 0 = pass (no PAN or CVV found; test cards and masked numbers may be listed),
            1 = fail (a PAN, a CVV value, a logged or stored CVV, or a mask that shows too much),
            2 = not verified (files that could not be scanned) or blocked (a path missing, nothing to scan).
The last line printed is the result.
"""
import argparse
import csv
import fnmatch
import io
import json
import os
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
REFS = HERE.parent / "references"

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mstack", ".tox", ".mypy_cache"}
SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tif", ".tiff", ".woff", ".woff2", ".ttf",
            ".otf", ".eot", ".mp3", ".mp4", ".mov", ".wav", ".m4a", ".ogg", ".webm", ".avi"}
UNSCANNED_EXT = {".pdf", ".xlsx", ".xls", ".xlsm", ".docx", ".doc", ".pptx", ".zip", ".gz", ".tgz", ".tar", ".7z",
                 ".bz2", ".xz", ".rar", ".sqlite", ".sqlite3", ".db", ".parquet", ".avro", ".orc", ".numbers"}
DATA_EXT = {".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".sql", ".xml", ".yaml", ".yml", ".txt", ".dat", ".har"}

RUN = re.compile(r"(?<![0-9A-Za-z_.\-])\d+(?:[ -]\d+)*(?![0-9A-Za-z_]|[.\-]\d)")
MASKCH = "*xX•#"
MASKED = re.compile(r"(?<![0-9A-Za-z_])[0-9*xX•#](?:[ -]?[0-9*xX•#]){11,22}(?![0-9A-Za-z_])")
LOGCALL = re.compile(r"(?i)(\blog(?:ger)?\.(?:info|debug|warn|warning|error|critical|fatal|trace|log)\b|\blogging\.\w+"
                     r"|console\.(?:log|info|debug|warn|error)|\bprint(?:ln|f)?\s*\(|\bputs\b|System\.out\.print"
                     r"|\bfmt\.(?:Print|Sprint|Fprint)\w*|\bLog\.[deiwv]\s*\(|\bslog\.\w+)")


def load_json(name):
    with open(REFS / name) as fh:
        return json.load(fh)


def luhn(digits):
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def network_of(digits, networks):
    for net in networks:
        v = net["value"]
        if len(digits) not in v.get("lengths", []):
            continue
        for p in v.get("prefixes", []):
            if digits.startswith(p):
                return net["name"]
        for lo, hi in v.get("ranges", []):
            head = digits[:len(lo)]
            if lo <= head <= hi:
                return net["name"]
    return None


def mask(digits):
    return digits[:6] + "*" * (len(digits) - 10) + digits[-4:]


def pans_in(line, networks):
    """Yield (digits, network) for each PAN-shaped number on the line."""
    for m in RUN.finditer(line):
        groups = re.split(r"[ -]", m.group(0))
        if len(groups) == 1:
            d = groups[0]
            if 13 <= len(d) <= 19 and luhn(d):
                net = network_of(d, networks)
                if net:
                    yield d, net
            continue
        i = 0
        while i < len(groups):
            found = None
            for j in range(len(groups), i, -1):
                d = "".join(groups[i:j])
                if 13 <= len(d) <= 19 and luhn(d):
                    net = network_of(d, networks)
                    if net:
                        found = (j, d, net)
                        break
            if found:
                yield found[1], found[2]
                i = found[0]
            else:
                i += 1


def masked_in(line):
    """Yield (shown_first, shown_last, text) for masked card numbers on the line."""
    for m in MASKED.finditer(line):
        raw = m.group(0)
        s = re.sub(r"[ -]", "", raw)
        if not (13 <= len(s) <= 19) or not any(c in MASKCH for c in s):
            continue
        mm = re.fullmatch(r"(\d*)([" + re.escape(MASKCH) + r"]+)(\d*)", s)
        if not mm or len(mm.group(2)) < 4 or len(mm.group(1)) + len(mm.group(3)) < 2:
            continue
        yield len(mm.group(1)), len(mm.group(3)), raw


def kind_of(path):
    ext = path.suffix.lower()
    name = path.name.lower()
    if ext == ".log" or ".log." in name or "log" in [p.lower() for p in path.parts[:-1]] or name.startswith("log"):
        return "log"
    if ext in DATA_EXT:
        return "data"
    return "code"


def walk(paths, excludes):
    for root in paths:
        if root.is_file():
            yield root
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for fn in sorted(filenames):
                yield pathlib.Path(dirpath) / fn


def excluded(path, excludes):
    s = str(path)
    return any(fnmatch.fnmatch(s, pat) or fnmatch.fnmatch(path.name, pat) for pat in excludes)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", type=pathlib.Path, help="files or folders to scan")
    ap.add_argument("--exclude", action="append", default=[], help="glob of paths to skip (repeatable); listed")
    ap.add_argument("--fail-on-test", action="store_true", help="treat known test card numbers as failures "
                    "(for production logs and exports, where even a test number should not appear)")
    ap.add_argument("--max-bytes", type=int, default=None, help="files larger than this are not scanned "
                    "(default from references/rules.json)")
    ap.add_argument("--show", type=int, default=50, help="most findings printed per kind (default 50)")
    ap.add_argument("--out", type=pathlib.Path, help="write a JSON report to this NEW file (refuses to overwrite)")
    args = ap.parse_args()

    for p in args.paths:
        if not p.exists():
            print(f"path does not exist: {p}")
            print(f"blocked: {p} does not exist; give the folder or file to scan")
            return 2
    if args.out and args.out.exists():
        print(f"blocked: {args.out} already exists; give a new file name for the report")
        return 2

    rules = load_json("rules.json")
    networks = load_json("card-prefixes.json")["networks"]
    tests = {c["value"] for c in load_json("test-cards.json")["cards"]}
    keep = rules["masked_keep_max"]["value"]
    names = sorted(rules["cvv_names"]["value"], key=len, reverse=True)
    max_bytes = args.max_bytes if args.max_bytes is not None else int(rules["max_bytes"]["value"])
    alt = "|".join(re.escape(n).replace("_", "[_-]?") for n in names)
    not_result = r"(?![A-Za-z0-9]|[_-](?:check|result|status|match|response|verified|present|provided|required))"
    cvv_ident = re.compile(r"(?i)(?<![A-Za-z0-9])(?:" + alt + r")" + not_result)
    cvv_value = re.compile(r"(?i)(?<![A-Za-z0-9])[\"']?(?:" + alt + r")[\"']?\s*(?::|=>|=)\s*[\"']?(\d{3,4})(?![\d.])"
                           r"|<(?:" + alt + r")>\s*(\d{3,4})\s*</")
    cvv_store = re.compile(r"(?i)(?<![A-Za-z0-9])(?:" + alt + r")[\"'`]?\s*(?:[=:]\s*)?(?:\w+\.)*(?:Column|CharField|"
                           r"IntegerField|TextField|SmallIntegerField|PositiveIntegerField|varchar|char|int|integer|"
                           r"text|numeric|smallint|string|bigint)\b")

    fails, test_hits, masked_ok, unscanned, skipped, excluded_list = [], [], [], [], [], []
    kinds = {"code": 0, "log": 0, "data": 0}
    nlines = 0
    files = 0
    out_resolved = args.out.resolve() if args.out else None

    for path in walk(args.paths, args.exclude):
        if out_resolved and path.resolve() == out_resolved:
            continue
        if excluded(path, args.exclude):
            excluded_list.append(str(path))
            continue
        ext = path.suffix.lower()
        if ext in SKIP_EXT:
            skipped.append(str(path))
            continue
        if ext in UNSCANNED_EXT:
            unscanned.append((str(path), f"{ext} is not read as text; export it to CSV or text and scan that"))
            continue
        try:
            size = path.stat().st_size
            if size > max_bytes:
                unscanned.append((str(path), f"{size} bytes is over --max-bytes {max_bytes}"))
                continue
            raw = path.read_bytes()
        except OSError as e:
            unscanned.append((str(path), f"unreadable: {e.strerror or e}"))
            continue
        if b"\x00" in raw[:8192]:
            unscanned.append((str(path), "binary or UTF-16 (NUL bytes); convert to UTF-8 text and scan that"))
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
        files += 1
        kind = kind_of(path)
        kinds[kind] += 1
        where = f"{path} ({kind})"

        file_real, file_test, file_cvv = [], [], []
        lines = text.splitlines()
        nlines += len(lines)
        for no, line in enumerate(lines, 1):
            for d, net in pans_in(line, networks):
                if d in tests:
                    file_test.append((no, f"{net} {mask(d)} is a known test card"))
                else:
                    file_real.append((no, f"PAN {net} {mask(d)}, Luhn-valid"))
            for first, last, raw_m in masked_in(line):
                if first > keep["first"] or last > keep["last"]:
                    fails.append((str(path), no, kind, f"MASK shows first {first} and last {last} digits "
                                  f"(at most {keep['first']} and {keep['last']})"))
                else:
                    masked_ok.append((str(path), no))
            for m in cvv_value.finditer(line):
                file_cvv.append((no, "CVV value *** in a CVV-like field"))
            if LOGCALL.search(line) and cvv_ident.search(line):
                fails.append((str(path), no, kind, "CVV logged: a log or print call names a CVV-like field"))
            if (ext in (".sql", ".prisma") or re.search(r"Column\(|Field\(", line)) and cvv_store.search(line):
                fails.append((str(path), no, kind, "CVV stored: a schema column is named like a CVV"))

        if ext in (".csv", ".tsv") and lines:
            try:
                rows = list(csv.reader(io.StringIO(text), delimiter="\t" if ext == ".tsv" else ","))
            except csv.Error:
                rows = []
            if rows:
                cols = [i for i, h in enumerate(rows[0]) if cvv_ident.fullmatch(h.strip().strip("\"'"))]
                for i in cols:
                    for rno, row in enumerate(rows[1:], 2):
                        if i < len(row) and re.fullmatch(r"\s*\d{3,4}\s*", row[i]):
                            file_cvv.append((rno, f"CVV value *** in column '{rows[0][i]}'"))

        for no, msg in file_real:
            fails.append((str(path), no, kind, msg))
        for no, msg in file_test:
            if args.fail_on_test:
                fails.append((str(path), no, kind, "TEST card (--fail-on-test): " + msg))
            else:
                test_hits.append((str(path), no, kind, msg))
        test_only = file_test and not file_real
        for no, msg in file_cvv:
            if test_only and not args.fail_on_test:
                test_hits.append((str(path), no, kind, msg + " beside test cards only"))
            else:
                fails.append((str(path), no, kind, msg))

    print(f"rules: {rules['rule_set']['value']} (3.3.1 no CVV kept, 3.4.1 masking), rule numbers unverified")
    print(f"prefix list and test-card list: example sets from memory (verified false); see references/")
    print(f"scanned: {files} text files ({kinds['code']} code, {kinds['log']} log, {kinds['data']} data), "
          f"{nlines} lines")
    if excluded_list:
        print(f"excluded by --exclude: {len(excluded_list)} files")
    if skipped:
        print(f"skipped by type (images, fonts, media): {len(skipped)} files")

    def show(label, items):
        for path, no, kind, msg in sorted(items)[:args.show]:
            print(f"{label} {path}:{no} ({kind}) {msg}")
        if len(items) > args.show:
            print(f"{label} ... {len(items) - args.show} more")

    show("FAIL", fails)
    show("TEST", test_hits)
    if masked_ok:
        p, n = masked_ok[0]
        print(f"masked numbers allowed: {len(masked_ok)} (first at {p}:{n})")
    for p, why in unscanned:
        print(f"NOT VERIFIED {p}: {why}")

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        report = {"rule_set": rules["rule_set"]["value"], "scanned_files": files, "lines": nlines,
                  "fail": [dict(path=p, line=n, kind=k, finding=m) for p, n, k, m in sorted(fails)],
                  "test": [dict(path=p, line=n, kind=k, finding=m) for p, n, k, m in sorted(test_hits)],
                  "masked_allowed": len(masked_ok),
                  "not_verified": [dict(path=p, why=w) for p, w in unscanned]}
        with open(args.out, "x") as fh:
            json.dump(report, fh, indent=2)
        print(f"report written: {args.out}")

    if files == 0 and not unscanned:
        print("blocked: no text files to scan under the paths given")
        return 2
    if fails:
        nf = len({p for p, _, _, _ in fails})
        print(f"RESULT fail: {len(fails)} card data findings in {nf} files")
        return 1
    if unscanned:
        print(f"RESULT not verified: {len(unscanned)} files could not be scanned")
        return 2
    extra = f"; {len(test_hits)} test card lines listed" if test_hits else ""
    print(f"RESULT pass: no PAN or CVV in {files} files{extra}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
