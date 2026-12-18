#!/usr/bin/env python3
"""Check computer system validation evidence from CSV files as a traceability matrix. Read-only.

  validation_pack.py <folder>                         finds requirements.csv, tests.csv, results.csv, deviations.csv
  validation_pack.py --requirements urs.csv --tests ts.csv --results tr.csv [--deviations dev.csv]
  validation_pack.py <folder> --out matrix.csv        also write the matrix to a NEW file (refuses to overwrite)
  validation_pack.py <folder> --map test_id="Script No" --map results.signed_by="Reviewer"

Files (CSV with a header row; extra columns are ignored):
  requirements  one row per requirement: req_id
  tests         one row per test: test_id, req_ids (one or more ids split by ; , | or space)
  results       one row per execution: test_id, result, executed_by, executed_on, signed_by, signed_on, deviation
                (if there is no results file, result columns in the tests file are used)
  deviations    optional; one row per deviation: deviation (its id). When given, every deviation
                reference must be found in it.

What it checks:
  coverage     every requirement is linked from at least one test
  links        every test links to at least one requirement, and only to requirements that exist
  ids          requirement and test ids are unique
  result       every test has a result row; "not run" words count as no result
  sign-off     every result names who signed it and when (a readable date); the sign-off date is not
               before the execution date; the same person executing and signing is a warning
  deviation    every failed test carries a deviation reference (found in the deviations file if given)
When a test was run more than once, the latest execution (by executed_on, then file order) is checked.

Result words come from references/result-values.json; an unknown word is not verified. The rule set
named in references/rule-set.json is mstack's reading of common practice, not a quotation of it.
Not regulatory or legal advice; a qualified person signs off the validation.

Columns are found by common names. --map canonical=header (repeatable) names a column the script missed, in
any file that has that header; --map results.canonical=header limits it to one file (requirements, tests,
results, deviations).

Dates: YYYY-MM-DD, optionally with a time (YYYY-MM-DDTHH:MM or YYYY-MM-DD HH:MM), or --date-format.

Exit codes: 0 = pass, 1 = fail (an uncovered requirement, a test with no or an unknown requirement, a
            duplicate id, a missing result, a missing sign-off, a sign-off before execution, a failed test
            with no deviation), 2 = not verified (an unknown result word, an unreadable date) or blocked
            (a file missing or empty, a column it cannot map). The last line printed is the result.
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
    "req_id": ["req_id", "requirement_id", "requirement", "urs_id", "req", "req_no", "id"],
    "test_id": ["test_id", "test", "test_no", "script_id", "test_script", "test_case", "case_id", "protocol_step", "id"],
    "req_ids": ["req_ids", "requirement_ids", "requirements", "req_id", "requirement_id", "traces_to", "urs_ids",
                "urs_id", "reqs"],
    "result": ["result", "outcome", "verdict", "status", "pass_fail", "test_result"],
    "executed_by": ["executed_by", "tester", "performed_by", "run_by", "executor"],
    "executed_on": ["executed_on", "execution_date", "executed", "run_on", "test_date", "performed_on"],
    "signed_by": ["signed_by", "reviewed_by", "approved_by", "signoff_by", "sign_off_by", "reviewer", "approver"],
    "signed_on": ["signed_on", "reviewed_on", "approved_on", "signoff_date", "sign_off_date", "signed_date",
                  "review_date", "approval_date"],
    "deviation": ["deviation", "deviation_id", "deviation_ref", "dev_id", "deviation_no", "incident", "id"],
}
FILES = {
    "requirements": ["requirements.csv", "urs.csv", "reqs.csv", "requirement.csv"],
    "tests": ["tests.csv", "test_scripts.csv", "test_cases.csv", "test.csv"],
    "results": ["results.csv", "test_results.csv", "executions.csv", "result.csv"],
    "deviations": ["deviations.csv", "deviation.csv", "incidents.csv"],
}
RESULT_COLS = ["result", "executed_by", "executed_on", "signed_by", "signed_on", "deviation"]


class Blocked(Exception):
    pass


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def load_refs():
    words = json.loads((REFS / "result-values.json").read_text(encoding="utf-8"))
    rules = json.loads((REFS / "rule-set.json").read_text(encoding="utf-8"))
    return ({k: {norm(w).replace("_", " ") for w in v["value"]} for k, v in words.items()}, rules)


def read_csv(path, what):
    if not path.exists():
        raise Blocked(f"{what} file {path} does not exist")
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)
            head = reader.fieldnames or []
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise Blocked(f"cannot read {what} file {path}: {exc}")
    if not head:
        raise Blocked(f"{what} file {path} has no header row")
    rows = [r for r in rows if any((v or "").strip() for v in r.values() if isinstance(v, str))]
    return head, rows


def find_col(head, canon, maps, required, what, exclude=()):
    scoped = f"{what}.{canon}"
    if scoped in maps:
        if maps[scoped] in head:
            return maps[scoped]
        raise Blocked(f"--map {scoped}={maps[scoped]!r}: no such column in the {what} file; columns seen: "
                      + ", ".join(head))
    if canon in maps and maps[canon] in head:
        return maps[canon]
    by_norm = {norm(h): h for h in head}
    for alias in ALIASES[canon]:
        if alias in by_norm and by_norm[alias] not in exclude:
            return by_norm[alias]
    if required:
        raise Blocked(f"no {canon} column in the {what} file; columns seen: {', '.join(head)}. "
                      f"Name it with --map {canon}=<header>")
    return None


def parse_date(text, fmt):
    s = (text or "").strip()
    if not s:
        return None
    if fmt:
        return datetime.datetime.strptime(s, fmt)
    for f in ("%Y-%m-%d", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
              "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.datetime.strptime(s, f)
        except ValueError:
            pass
    raise ValueError(s)


def split_ids(text):
    return [p for p in re.split(r"[;,|\s]+", (text or "").strip()) if p]


def locate(args):
    paths = {}
    folder = pathlib.Path(args.folder) if args.folder else None
    if folder is not None and not folder.is_dir():
        raise Blocked(f"{folder} is not a folder")
    for kind, names in FILES.items():
        given = getattr(args, kind)
        if given:
            paths[kind] = pathlib.Path(given)
        elif folder is not None:
            hit = next((folder / n for n in names if (folder / n).exists()), None)
            paths[kind] = hit
        else:
            paths[kind] = None
    if paths["requirements"] is None or paths["tests"] is None:
        seen = sorted(p.name for p in folder.iterdir()) if folder else []
        raise Blocked("need a requirements file and a tests file (requirements.csv, tests.csv)"
                      + (f"; files seen: {', '.join(seen) or 'none'}" if folder else ""))
    return paths


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?", help="folder holding requirements.csv, tests.csv, results.csv, deviations.csv")
    ap.add_argument("--requirements", help="requirements CSV")
    ap.add_argument("--tests", help="tests CSV")
    ap.add_argument("--results", help="results CSV (optional if the tests file has result columns)")
    ap.add_argument("--deviations", help="deviations CSV (optional)")
    ap.add_argument("--map", action="append", default=[], metavar="canonical=header",
                    help="name a column the script did not find; canonical names: " + " ".join(ALIASES))
    ap.add_argument("--date-format", help="strptime format for dates, e.g. %%d/%%m/%%Y")
    ap.add_argument("--out", help="write the traceability matrix to this NEW CSV file")
    args = ap.parse_args()

    try:
        maps = {}
        for m in args.map:
            if "=" not in m:
                raise Blocked(f"--map {m!r} is not canonical=header")
            k, v = m.split("=", 1)
            canon = k.strip().split(".", 1)[-1]
            scope = k.strip().split(".", 1)[0] if "." in k else None
            if canon not in ALIASES or (scope is not None and scope not in FILES):
                raise Blocked(f"--map {k.strip()!r} is not a canonical name; use one of: " + " ".join(ALIASES)
                              + " (optionally prefixed by a file: " + " ".join(f + "." for f in FILES) + ")")
            maps[k.strip()] = v.strip()
        if not args.folder and not (args.requirements and args.tests):
            raise Blocked("give a folder, or --requirements and --tests")
        if args.out and pathlib.Path(args.out).exists():
            raise Blocked(f"--out {args.out} already exists; give a new file name")
        words, rules = load_refs()
        paths = locate(args)

        rhead, rrows = read_csv(paths["requirements"], "requirements")
        rcol = find_col(rhead, "req_id", maps, True, "requirements")
        thead, trows = read_csv(paths["tests"], "tests")
        tcol = find_col(thead, "test_id", maps, True, "tests")
        lcol = find_col(thead, "req_ids", maps, True, "tests", exclude=(tcol,))
        if paths["results"] is not None:
            xhead, xrows = read_csv(paths["results"], "results")
            xsrc = paths["results"].name
        elif find_col(thead, "result", maps, False, "tests"):
            xhead, xrows, xsrc = thead, trows, paths["tests"].name + " (result columns)"
        else:
            raise Blocked("no results file (results.csv) and no result column in the tests file")
        xt = find_col(xhead, "test_id", maps, True, "results")
        xc = {c: find_col(xhead, c, maps, c == "result", "results", exclude=(xt,)) for c in RESULT_COLS}
        dev_ids = None
        if paths["deviations"] is not None:
            dhead, drows = read_csv(paths["deviations"], "deviations")
            dcol = find_col(dhead, "deviation", maps, True, "deviations")
            dev_ids = {(r.get(dcol) or "").strip() for r in drows if (r.get(dcol) or "").strip()}
        if not rrows:
            raise Blocked(f"{paths['requirements']} has no requirement rows")
        if not trows:
            raise Blocked(f"{paths['tests']} has no test rows")
    except Blocked as exc:
        print(f"blocked: {exc}")
        return 2

    fails, unverified, warns = [], [], []
    print(f"rule set: {rules['rule_set']['value']}")
    print("  (named from memory, not read in the primary text: verified false; not regulatory advice)")
    print(f"files: requirements {paths['requirements'].name}, tests {paths['tests'].name}, results {xsrc}, "
          f"deviations {paths['deviations'].name if paths['deviations'] else 'none given'}")

    reqs, seen = [], set()
    for i, r in enumerate(rrows, 2):
        rid = (r.get(rcol) or "").strip()
        if not rid:
            fails.append(f"requirements row {i}: no requirement id")
            continue
        if rid in seen:
            fails.append(f"{rid}: requirement id used more than once")
            continue
        seen.add(rid)
        reqs.append(rid)

    tests, links, tseen = [], {}, set()
    for i, r in enumerate(trows, 2):
        tid = (r.get(tcol) or "").strip()
        if not tid:
            fails.append(f"tests row {i}: no test id")
            continue
        if tid in tseen:
            fails.append(f"{tid}: test id used more than once")
            continue
        tseen.add(tid)
        tests.append(tid)
        ids = split_ids(r.get(lcol))
        links[tid] = ids
        if not ids:
            fails.append(f"{tid}: links to no requirement")
        for rid in ids:
            if rid not in seen:
                fails.append(f"{tid}: links to {rid}, which is not in the requirements file")

    covered = {}
    for tid in tests:
        for rid in links[tid]:
            covered.setdefault(rid, []).append(tid)
    for rid in reqs:
        if rid not in covered:
            fails.append(f"{rid}: not covered by any test")

    runs = {}
    for i, r in enumerate(xrows, 2):
        tid = (r.get(xt) or "").strip()
        if tid:
            runs.setdefault(tid, []).append((i, r))
    for tid in runs:
        if tid not in tseen:
            warns.append(f"{tid}: result row for a test that is not in the tests file")

    def val(row, c):
        return (row.get(xc[c]) or "").strip() if xc[c] else ""

    outcome = {}
    for tid in tests:
        rows = runs.get(tid, [])
        if not rows:
            fails.append(f"{tid}: no result recorded")
            outcome[tid] = ("no result", {})
            continue
        if len(rows) > 1:
            def key(item):
                try:
                    d = parse_date(val(item[1], "executed_on"), args.date_format)
                except ValueError:
                    d = None
                return (d or datetime.datetime.min, item[0])
            rows = sorted(rows, key=key)
            warns.append(f"{tid}: executed {len(rows)} times; the latest (results row {rows[-1][0]}) is checked")
        row = rows[-1][1]
        word = norm(val(row, "result")).replace("_", " ")
        if word in words["pass"]:
            kind = "pass"
        elif word in words["fail"]:
            kind = "fail"
        elif word in words["not_run"] or not word:
            fails.append(f"{tid}: no result recorded (result is {val(row, 'result') or 'empty'!r})")
            outcome[tid] = ("no result", row)
            continue
        else:
            unverified.append(f"{tid}: result word {val(row, 'result')!r} is not in references/result-values.json")
            outcome[tid] = ("unknown", row)
            continue
        outcome[tid] = (kind, row)
        signer, signed = val(row, "signed_by"), val(row, "signed_on")
        if not signer:
            fails.append(f"{tid}: sign-off has no name")
        if not signed:
            fails.append(f"{tid}: sign-off has no date")
        sd = ed = None
        try:
            sd = parse_date(signed, args.date_format)
        except ValueError:
            unverified.append(f"{tid}: unreadable sign-off date {signed!r}")
        try:
            ed = parse_date(val(row, "executed_on"), args.date_format)
        except ValueError:
            unverified.append(f"{tid}: unreadable execution date {val(row, 'executed_on')!r}")
        if xc["executed_on"] and not val(row, "executed_on"):
            warns.append(f"{tid}: no execution date; sign-off order not checked")
        if sd and ed and sd.date() < ed.date():
            fails.append(f"{tid}: signed on {signed}, before it was executed on {val(row, 'executed_on')}")
        execu = val(row, "executed_by")
        if signer and execu and norm(signer) == norm(execu):
            warns.append(f"{tid}: executed and signed by the same person ({signer})")
        if kind == "fail":
            dev = val(row, "deviation")
            if not dev:
                fails.append(f"{tid}: failed with no deviation reference")
            elif dev_ids is not None:
                for d in split_ids(dev):
                    if d not in dev_ids:
                        fails.append(f"{tid}: deviation {d} is not in the deviations file")

    for rid in reqs:
        tids = covered.get(rid, [])
        if tids and not any(outcome.get(t, ("",))[0] == "pass" for t in tids):
            warns.append(f"{rid}: no passing test (tests: {', '.join(tids)})")

    n_pass = sum(1 for k, _ in outcome.values() if k == "pass")
    n_fail = sum(1 for k, _ in outcome.values() if k == "fail")
    print(f"checked {len(reqs)} requirements, {len(tests)} tests, {sum(len(v) for v in runs.values())} result rows: "
          f"{n_pass} passed, {n_fail} failed, {len(reqs) - sum(1 for r in reqs if r in covered)} requirements uncovered")
    for f in fails:
        print(f"FAIL {f}")
    for u in unverified:
        print(f"NOT VERIFIED {u}")
    for w in warns:
        print(f"WARN {w}")

    if args.out:
        out = pathlib.Path(args.out)
        try:
            with open(out, "x", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["req_id", "test_id", "result", "executed_by", "executed_on", "signed_by", "signed_on",
                            "deviation"])
                for rid in reqs:
                    for tid in covered.get(rid, []) or [""]:
                        kind, row = outcome.get(tid, ("no test", {}))
                        w.writerow([rid, tid, kind] + [val(row, c) if row else "" for c in RESULT_COLS[1:]])
            print(f"matrix written to {out} (new file)")
        except FileExistsError:
            print(f"blocked: --out {out} already exists; give a new file name")
            return 2

    if fails:
        print(f"RESULT fail: {len(fails)} finding(s); first: {fails[0]}")
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s); first: {unverified[0]}")
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
