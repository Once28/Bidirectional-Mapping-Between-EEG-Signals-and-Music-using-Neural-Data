#!/usr/bin/env python3
"""Compare a rating engine's premiums with a table of expected results, case by case. Read-only.

  rating_test.py expected.csv output.csv
  rating_test.py expected.csv output.json --tolerance 0.05
  rating_test.py expected.csv output.csv --tolerance-pct 0.5 --out .mstack/rating-diff.csv
  rating_test.py expected.csv output.csv --map id="Test No" --map actual="Gross Premium"

Files:
  expected   CSV or JSON (a list of objects, or {"cases": [...]}). One row per test case: a case id, the
             rating inputs (age, region, sum_insured, ...) and the expected premium. An optional
             "tolerance" column sets an absolute tolerance for that case only.
  output     CSV or JSON from the rating engine: a case id and the premium it calculated. If it also
             echoes input columns with the same names as the expected table, those are compared too.

What it checks, per case:
  present     every expected case has exactly one row in the output (missing or repeated = fail)
  inputs      input columns found in both files hold the same values (a different input = fail: the
              premium was rated on something else)
  currency    a currency column in both files agrees (fail if not)
  premium     |output - expected| is within the tolerance; the difference and the percentage are shown.
              Differences inside the tolerance are listed as info, not hidden.
  readable    an expected or output premium that is blank or not a number (DECLINE, ERROR) is not
              verified: the case could not be compared
Output cases with no expected row, and output rows with no case id, are listed as a warning (not
tested), not a failure.

Tolerance: --tolerance is absolute money (default from references/defaults.json, 0.01). With
--tolerance-pct the allowed difference is the larger of the two. A per-case "tolerance" column wins.
All money is handled as Decimal. Currency signs, spaces and thousands commas are stripped; (12.50) is -12.50.

It compares against the user's own expected table. It does not know whether the expected premiums match
a filed or approved rate plan. Not actuarial, legal or regulatory advice; a qualified person signs off.

--out writes a new CSV with one row per case (status, expected, actual, difference). It refuses to
overwrite an existing file.

Column names are found by common names (case_id, test_id, id; expected_premium, expected; premium,
actual_premium, calculated_premium, gross_premium). --map id=, --map expected=, --map actual= name others
(a mapped id is used in whichever file has that column; the other file falls back to the common names).

Exit codes: 0 pass, 1 fail, 2 not verified or blocked. The last line is "RESULT pass", "RESULT fail: ...",
"RESULT not verified: ..." or "blocked: ...".
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
DEFAULTS = HERE.parent / "references" / "defaults.json"

ID_NAMES = ["case_id", "test_id", "test_case", "case", "id", "case_no", "test_no"]
EXP_NAMES = ["expected_premium", "expected", "expected_total_premium", "premium_expected", "premium"]
ACT_NAMES = ["actual_premium", "calculated_premium", "premium", "gross_premium", "total_premium", "output_premium",
             "result"]
SKIP_INPUT = {"tolerance", "notes", "note", "description", "comment", "comments", "status"}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def blocked(msg):
    print(f"blocked: {msg}")
    return 2


def load_defaults():
    tol = Decimal("0.01")
    note = "built-in 0.01"
    try:
        data = json.loads(DEFAULTS.read_text())
        entry = data.get("tolerance_abs", {})
        tol = Decimal(str(entry["value"]))
        note = f"{entry['value']} from references/defaults.json (verified: {str(entry.get('verified', False)).lower()})"
    except (OSError, ValueError, KeyError, InvalidOperation):
        pass
    return tol, note


def read_table(path):
    """Return (headers, rows) with normalised header names. Raises ValueError with a reason."""
    p = pathlib.Path(path)
    if not p.is_file():
        raise ValueError(f"{path} not found")
    text = p.read_text(encoding="utf-8-sig")
    if not text.strip():
        raise ValueError(f"{path} is empty")
    if p.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"{path} is not valid JSON ({e})")
        if isinstance(data, dict):
            for key in ("cases", "results", "rows", "data"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise ValueError(f"{path}: expected a list of objects or {{\"cases\": [...]}}")
        headers = []
        for r in data:
            for k in r:
                if norm(k) not in headers:
                    headers.append(norm(k))
        rows = [{norm(k): ("" if v is None else str(v)) for k, v in r.items()} for r in data]
        return headers, rows
    reader = csv.DictReader(text.splitlines())
    if not reader.fieldnames:
        raise ValueError(f"{path} has no header row")
    headers = [norm(h) for h in reader.fieldnames]
    rows = []
    for r in reader:
        rows.append({norm(k): (v or "").strip() for k, v in r.items() if k is not None})
    return headers, rows


def money(text):
    s = str(text).strip()
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[\s,()$€£¥₹]", "", s)
    s = re.sub(r"^[A-Za-z]{3}", "", s)
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    if not v.is_finite():
        return None
    return -v if neg else v


def pick(headers, names, mapped):
    if mapped and norm(mapped) in headers:
        return norm(mapped)
    for n in names:
        if n in headers:
            return n
    return None


def same(a, b):
    da, db = money(a), money(b)
    if da is not None and db is not None:
        return da == db
    return str(a).strip().casefold() == str(b).strip().casefold()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("expected", help="table of test cases with expected premiums (.csv or .json)")
    ap.add_argument("output", help="rating engine output with calculated premiums (.csv or .json)")
    ap.add_argument("--tolerance", help="absolute tolerance in money, e.g. 0.01")
    ap.add_argument("--tolerance-pct", help="percentage tolerance, e.g. 0.5; the larger allowance wins")
    ap.add_argument("--decimals", type=int, default=2, help="decimals for shown differences (default 2)")
    ap.add_argument("--map", action="append", default=[], help="id=COL, expected=COL or actual=COL")
    ap.add_argument("--out", help="new CSV with one row per case; refuses to overwrite")
    args = ap.parse_args()

    maps = {}
    for m in args.map:
        if "=" not in m:
            return blocked(f"--map needs name=column, got {m!r}")
        k, v = m.split("=", 1)
        if norm(k) not in ("id", "expected", "actual"):
            return blocked(f"--map name must be id, expected or actual, got {k!r}")
        maps[norm(k)] = v

    def check_map(key, *heads):
        if key in maps and not any(norm(maps[key]) in h for h in heads):
            return f"--map {key}={maps[key]!r} names a column in neither file"
        return None
    if args.out and pathlib.Path(args.out).exists():
        return blocked(f"{args.out} exists; give a new file name for --out")

    try:
        eh, erows = read_table(args.expected)
        oh, orows = read_table(args.output)
    except ValueError as e:
        return blocked(str(e))
    if not erows:
        return blocked(f"{args.expected} has no test cases")
    if not orows:
        return blocked(f"{args.output} has no rows")

    for key in maps:
        bad = check_map(key, eh, oh)
        if bad:
            return blocked(bad)
    eid = pick(eh, ID_NAMES, maps.get("id"))
    oid = pick(oh, ID_NAMES, maps.get("id"))
    ecol = pick(eh, EXP_NAMES, maps.get("expected"))
    ocol = pick(oh, ACT_NAMES, maps.get("actual"))
    # a mapped id names the column in whichever file has it; the other file uses its common names
    missing = []
    if not eid:
        missing.append(f"case id in expected (columns seen: {', '.join(eh)})")
    if not ecol:
        missing.append(f"expected premium in expected (columns seen: {', '.join(eh)})")
    if not oid:
        missing.append(f"case id in output (columns seen: {', '.join(oh)})")
    if not ocol:
        missing.append(f"premium in output (columns seen: {', '.join(oh)})")
    if missing:
        return blocked("cannot find " + "; ".join(missing) + ". Use --map id=, --map expected=, --map actual=")

    default_tol, tol_note = load_defaults()
    try:
        abs_tol = Decimal(args.tolerance) if args.tolerance is not None else default_tol
        pct_tol = Decimal(args.tolerance_pct) if args.tolerance_pct is not None else None
    except InvalidOperation:
        return blocked("--tolerance and --tolerance-pct take numbers")
    if abs_tol < 0 or (pct_tol is not None and pct_tol < 0):
        return blocked("tolerances cannot be negative")
    if args.tolerance is not None:
        tol_note = f"{abs_tol} (from --tolerance)"
    q = Decimal(1).scaleb(-args.decimals)

    ids = [r.get(eid, "").strip() for r in erows]
    blank = [i + 2 for i, v in enumerate(ids) if not v]
    if blank:
        return blocked(f"expected table has rows with no case id (rows {', '.join(map(str, blank))})")
    dup_exp = sorted({v for v in ids if ids.count(v) > 1})
    if dup_exp:
        return blocked(f"expected table repeats case id(s) {', '.join(dup_exp)}; which expected premium is meant?")

    out_by = {}
    for r in orows:
        out_by.setdefault(r.get(oid, "").strip(), []).append(r)
    input_cols = [c for c in eh if c not in (eid, ecol) and c not in SKIP_INPUT and c in oh and c != ocol]
    cur = "currency" if "currency" in eh and "currency" in oh else None
    if cur in input_cols:
        input_cols.remove(cur)

    print(f"rating-test: {len(erows)} expected case(s) in {args.expected}, {len(orows)} output row(s) in {args.output}")
    print(f"columns: id={eid}/{oid}, expected={ecol}, output premium={ocol}")
    print(f"tolerance: absolute {tol_note}" + (f"; or {pct_tol}% of expected, whichever is larger" if pct_tol is not None else ""))
    print("inputs compared: " + (", ".join(input_cols) if input_cols else "none (output does not echo inputs)"))

    fails, unverified, infos, report = [], [], [], []
    passed = 0
    for r in erows:
        cid = r[eid].strip()
        exp = money(r.get(ecol, ""))
        got_rows = out_by.get(cid, [])
        row = {"case_id": cid, "expected": r.get(ecol, ""), "actual": "", "difference": "", "status": ""}
        if not got_rows:
            fails.append(f"FAIL {cid}: no output row for this case (expected {r.get(ecol, '')})")
            row["status"] = "fail: missing"
            report.append(row)
            continue
        if len(got_rows) > 1:
            prem = ", ".join(g.get(ocol, "") for g in got_rows)
            fails.append(f"FAIL {cid}: {len(got_rows)} output rows for one case (premiums {prem})")
            row["status"] = "fail: repeated"
            report.append(row)
            continue
        got = got_rows[0]
        row["actual"] = got.get(ocol, "")
        bad_in = [f"{c} expected {r.get(c, '')!r}, output {got.get(c, '')!r}" for c in input_cols
                  if not same(r.get(c, ""), got.get(c, ""))]
        if cur and r.get(cur, "").strip() and got.get(cur, "").strip() and not same(r[cur], got[cur]):
            bad_in.append(f"currency expected {r[cur]!r}, output {got[cur]!r}")
        if bad_in:
            fails.append(f"FAIL {cid}: inputs differ, so the premium was rated on other data: " + "; ".join(bad_in))
            row["status"] = "fail: inputs differ"
            report.append(row)
            continue
        act = money(got.get(ocol, ""))
        if exp is None:
            unverified.append(f"NOT VERIFIED {cid}: expected premium {r.get(ecol, '')!r} is not a number")
            row["status"] = "not verified"
            report.append(row)
            continue
        if act is None:
            unverified.append(f"NOT VERIFIED {cid}: output premium {got.get(ocol, '')!r} is not a number")
            row["status"] = "not verified"
            report.append(row)
            continue
        case_tol = abs_tol
        tol_src = "absolute"
        if r.get("tolerance", "").strip():
            t = money(r["tolerance"])
            if t is None or t < 0:
                unverified.append(f"NOT VERIFIED {cid}: tolerance {r['tolerance']!r} is not a number")
                row["status"] = "not verified"
                report.append(row)
                continue
            case_tol, tol_src = t, "case"
        elif pct_tol is not None:
            p = abs(exp) * pct_tol / 100
            if p > case_tol:
                case_tol, tol_src = p, f"{pct_tol}%"
        diff = act - exp
        pct = (diff / exp * 100).quantize(Decimal("0.01"), ROUND_HALF_UP) if exp != 0 else None
        pct_s = f", {pct:+}%" if pct is not None else ""
        d = diff.quantize(q, ROUND_HALF_UP)
        row["difference"] = str(d)
        if abs(diff) > case_tol:
            fails.append(f"FAIL {cid}: premium {act} expected {exp}, off by {d:+}{pct_s} "
                         f"(tolerance {case_tol.quantize(q, ROUND_HALF_UP)} {tol_src})")
            row["status"] = "fail: outside tolerance"
        else:
            passed += 1
            row["status"] = "pass"
            if diff != 0:
                infos.append(f"info {cid}: premium {act} expected {exp}, off by {d:+}{pct_s}, within tolerance "
                             f"{case_tol.quantize(q, ROUND_HALF_UP)} ({tol_src})")
        report.append(row)

    extra = sorted(k for k in out_by if k and k not in set(ids))
    warns = []
    if extra:
        warns.append(f"warning: {len(extra)} output case(s) have no expected row and were not tested: {', '.join(extra)}")
    no_id = len(out_by.get("", []))
    if no_id:
        warns.append(f"warning: {no_id} output row(s) have no case id and were not tested")

    for line in fails + unverified + infos + warns:
        print(line)
    print(f"{passed} of {len(erows)} case(s) match within tolerance")

    if args.out:
        outp = pathlib.Path(args.out)
        if outp.exists():
            return blocked(f"{args.out} exists; give a new file name for --out")
        outp.parent.mkdir(parents=True, exist_ok=True)
        with open(outp, "x", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["case_id", "status", "expected", "actual", "difference"])
            w.writeheader()
            w.writerows(report)
        print(f"wrote {outp}")

    print("checked against your expected table only; not actuarial, legal or regulatory advice")
    if fails:
        print(f"RESULT fail: {len(fails)} case(s) wrong" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} case(s) could not be compared; {passed} matched")
        return 2
    print(f"RESULT pass: {passed} of {len(erows)} case(s) match within tolerance")
    return 0


if __name__ == "__main__":
    sys.exit(main())
