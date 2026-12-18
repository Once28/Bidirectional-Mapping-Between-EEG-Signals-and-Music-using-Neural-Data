#!/usr/bin/env python3
"""Check goals and key results (OKRs): measurable targets, owners, due dates, progress maths and a source. Read-only.

  okr_check.py okrs.csv                                  one row per key result
  okr_check.py okrs.json                                 {"objectives": [{"objective", "owner", "due", "key_results": [...]}]}
  okr_check.py okrs.csv --metrics metrics.csv --as-of 2026-12-10
  okr_check.py okrs.csv --map key_result="KR" --map current="Now"

What it checks, per key result:
  measurable  the target is a number, and a unit is given (a unit column, or text after the number, or %)
  change      the target differs from the start value (otherwise there is nothing to measure)
  owner       an owner is named (a key result in a .json file may take its objective's owner)
  due date    a due date is given and is a real YYYY-MM-DD date (or --date-format)
  progress    stated progress % = (current - start) / (target - start) x 100, within the tolerance in
              references/okr-rules.json (default 1 point; --tolerance overrides). Works for targets that go down.
  source      with --metrics: the key result names a metric, the metric is in the file, and the file's value
              (the latest on or before --as-of when the file has dates) equals the current value
Key results past their due date on --as-of and below 100% are listed for information; they do not fail.

Metrics file (CSV): columns metric and value, optional date. Or JSON: {"metric name": value, ...}.
Numbers may carry commas, a currency sign or %; they are read with Decimal.
Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: objective key_result owner due_date start target current unit progress metric.

Results: pass when every key result checks out and every current value ties to --metrics.
  fail          a target with no number or unit, no owner, no due date, a stated % that does not recompute,
                a current value that differs from the source, a target equal to its start
  not verified  a start or current value is missing or unreadable so progress cannot be recomputed,
                a metric not found in the source, or no --metrics given (current values not tied to a source)
  blocked       the file is missing or empty, or no key result column can be found

Exit codes: 0 = pass, 1 = fail, 2 = not verified or blocked. The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "okr-rules.json"

ALIASES = {
    "objective": ["objective", "goal", "objective_name", "o"],
    "key_result": ["key_result", "kr", "key_result_name", "result", "keyresult"],
    "owner": ["owner", "kr_owner", "responsible", "dri", "assignee"],
    "due_date": ["due_date", "due", "deadline", "target_date", "end_date", "by"],
    "start": ["start", "start_value", "baseline", "from", "initial"],
    "target": ["target", "target_value", "goal_value", "to"],
    "current": ["current", "current_value", "actual", "now", "latest"],
    "unit": ["unit", "units", "uom", "measure"],
    "progress": ["progress", "progress_pct", "progress_percent", "percent_complete", "pct", "score"],
    "metric": ["metric", "metric_name", "source_metric", "kpi", "source"],
}
NUM = re.compile(r"^\s*[^\d\-+.]{0,3}\s*([-+]?[\d,]*\.?\d+)\s*(.*)$")


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def number(text):
    """Return (Decimal, unit text) or (None, '') when empty; ValueError when there is no leading number."""
    if text is None:
        return None, ""
    s = str(text).strip()
    if s == "":
        return None, ""
    m = NUM.match(s)
    if not m:
        raise ValueError(s)
    try:
        value = Decimal(m.group(1).replace(",", ""))
    except InvalidOperation:
        raise ValueError(s)
    return value, m.group(2).strip()


def fmt(d):
    q = d.quantize(Decimal("0.1"), ROUND_HALF_UP)
    text = format(q, "f")
    return text[:-2] if text.endswith(".0") else text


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


def read_csv(path, mapping):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = map_headers(headers, mapping)
    krs = []
    if "key_result" not in cols:
        return krs, headers, cols
    for i, row in enumerate(rows, 2):
        kr = {c: (row.get(cols[c]) or "").strip() if c in cols else "" for c in ALIASES}
        if not kr["key_result"]:
            continue
        kr["_where"] = f"row {i}"
        krs.append(kr)
    return krs, headers, cols


def read_json(path, mapping):
    data = json.loads(path.read_text(encoding="utf-8"))
    objectives = data.get("objectives", data.get("okrs", [])) if isinstance(data, dict) else data
    krs, seen = [], set()
    for oi, obj in enumerate(objectives or [], 1):
        if not isinstance(obj, dict):
            continue
        seen.update(obj.keys())
        ocols = map_headers(list(obj.keys()), mapping)
        oget = lambda c: "" if c not in ocols or obj.get(ocols[c]) is None else str(obj.get(ocols[c])).strip()
        items = obj.get("key_results") or obj.get("krs") or obj.get("results") or []
        for ki, item in enumerate(items, 1):
            if not isinstance(item, dict):
                continue
            seen.update(item.keys())
            kcols = map_headers(list(item.keys()), mapping)
            kr = {c: "" if c not in kcols or item.get(kcols[c]) is None else str(item.get(kcols[c])).strip()
                  for c in ALIASES}
            if not kr["key_result"]:
                kr["key_result"] = f"objective {oi} key result {ki}"
            kr["objective"] = kr["objective"] or oget("objective")
            for c in ("owner", "due_date"):
                if not kr[c] and oget(c):
                    kr[c] = oget(c)
                    kr["_inherited_" + c] = True
            kr["_where"] = f"objective {oi} key result {ki}"
            krs.append(kr)
    return krs, sorted(seen)


def read_metrics(path, asof, date_format):
    """Return {normalised metric name: (Decimal value, date text, display name)}; bad lines listed."""
    values, bad, dates = {}, [], {}
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        for k, v in (data.get("metrics", data) if isinstance(data, dict) else {}).items():
            try:
                val, _ = number(v)
            except ValueError:
                bad.append(f"{k}: unreadable value {v!r}")
                continue
            if val is not None:
                values[norm(k)] = (val, "", k)
        return values, bad
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        normed = {norm(h): h for h in (reader.fieldnames or [])}
        mcol = next((normed[n] for n in ("metric", "metric_name", "name", "kpi") if n in normed), None)
        vcol = next((normed[n] for n in ("value", "current", "actual", "amount") if n in normed), None)
        dcol = next((normed[n] for n in ("date", "as_of", "period_end", "week_ending") if n in normed), None)
        if not mcol or not vcol:
            raise KeyError(", ".join(reader.fieldnames or []))
        for i, row in enumerate(reader, 2):
            name = (row.get(mcol) or "").strip()
            if not name:
                continue
            dtext = (row.get(dcol) or "").strip() if dcol else ""
            d = datetime.date.min
            if dtext:
                try:
                    d = datetime.datetime.strptime(dtext, date_format).date()
                except ValueError:
                    bad.append(f"row {i}: unreadable date {dtext!r}")
                    continue
                if d > asof:
                    continue
            try:
                val, _ = number(row.get(vcol))
            except ValueError:
                bad.append(f"row {i}: unreadable value {row.get(vcol)!r}")
                continue
            if val is None:
                continue
            key = norm(name)
            prev = dates.get(key)
            if prev is None or d >= prev:
                dates[key] = d
                values[key] = (val, dtext, name)
    return values, bad


def load_rules():
    try:
        data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Decimal("1"), Decimal("0"), False
    tol = data.get("progress_tolerance_points", {})
    src = data.get("source_tolerance", {})
    verified = bool(tol.get("verified")) and bool(src.get("verified"))
    return Decimal(str(tol.get("value", 1))), Decimal(str(src.get("value", 0))), verified


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("okrs", type=pathlib.Path, help="a .csv (one row per key result) or a .json file of objectives")
    ap.add_argument("--metrics", type=pathlib.Path, help="source metrics file (.csv with metric,value[,date] or .json)")
    ap.add_argument("--as-of", help="date for overdue and for picking metric values (YYYY-MM-DD; default today)")
    ap.add_argument("--tolerance", help="allowed gap in percentage points between stated and recomputed progress")
    ap.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of due dates and metric dates")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER",
                    help="name the column for a canonical field (repeatable)")
    args = ap.parse_args()

    mapping = {}
    for m in args.map:
        canon, _, actual = m.partition("=")
        canon = canon.strip()
        if canon not in ALIASES or not actual:
            print(f"--map {m!r}: {canon!r} is not a canonical name ({' '.join(ALIASES)})")
            print("blocked: fix the --map argument")
            return 2

    for m in args.map:
        canon, _, actual = m.partition("=")
        mapping[canon.strip()] = actual.strip().strip('"')

    if args.as_of:
        try:
            asof = datetime.datetime.strptime(args.as_of, "%Y-%m-%d").date()
        except ValueError:
            print(f"--as-of {args.as_of!r} is not YYYY-MM-DD")
            print("blocked: give --as-of as YYYY-MM-DD")
            return 2
    else:
        asof = datetime.date.today()

    tol, src_tol, rules_verified = load_rules()
    if args.tolerance is not None:
        try:
            tol = Decimal(args.tolerance)
        except InvalidOperation:
            print("blocked: --tolerance is not a number")
            return 2

    path = args.okrs
    if not path.exists():
        print(f"{path} does not exist")
        print("blocked: no OKR file at that path")
        return 2
    try:
        if path.suffix.lower() == ".json":
            krs, seen = read_json(path, mapping)
            cols = None
        else:
            krs, seen, cols = read_csv(path, mapping)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"could not read {path}: {exc}")
        print("blocked: the OKR file cannot be read")
        return 2
    if cols is not None and "key_result" not in cols:
        print(f"columns seen: {', '.join(seen) or '(none)'}")
        print("no key result column found; name it with --map key_result=\"<header>\"")
        print("blocked: no key result column")
        return 2
    if not krs:
        print(f"columns seen: {', '.join(seen) or '(none)'}")
        print("blocked: no key results found in the file")
        return 2

    metrics = None
    if args.metrics:
        if not args.metrics.exists():
            print(f"{args.metrics} does not exist")
            print("blocked: no metrics file at that path")
            return 2
        try:
            metrics, mbad = read_metrics(args.metrics, asof, args.date_format)
        except KeyError as exc:
            print(f"metrics columns seen: {exc.args[0]}; need a metric column and a value column")
            print("blocked: metrics file columns cannot be mapped")
            return 2
        except (OSError, ValueError) as exc:
            print(f"could not read {args.metrics}: {exc}")
            print("blocked: the metrics file cannot be read")
            return 2
        for b in mbad:
            print(f"WARN metrics {b}; skipped")

    objectives = sorted({k["objective"] for k in krs if k["objective"]})
    print(f"Checked {len(krs)} key results under {len(objectives)} objectives in {path.name}, as of {asof}")
    print(f"progress tolerance {fmt(tol)} points" + ("" if rules_verified else
          " (mstack default from references/okr-rules.json, unverified; set your own with --tolerance)"))
    if metrics is not None:
        print(f"source: {args.metrics.name}, {len(metrics)} metrics")
    else:
        print("source: none given (--metrics); current values are not tied to a source")

    fails, unverified, info, failed_krs = [], [], [], set()
    ok_count = 0
    for kr in krs:
        name = kr["key_result"]
        tag = f"{name} ({kr['_where']})"
        kfails, kunv = [], []

        try:
            target, tunit = number(kr["target"])
        except ValueError:
            target, tunit = None, ""
            kfails.append(f"target {kr['target']!r} has no number, so it is not measurable")
        if target is None and not kfails:
            kfails.append("no target value, so it is not measurable")
        unit = kr["unit"] or tunit
        if target is not None and not unit:
            kfails.append("target has no unit (add a unit column or write it after the number)")

        if not kr["owner"]:
            kfails.append("no owner")
        due = None
        if not kr["due_date"]:
            kfails.append("no due date")
        else:
            try:
                due = datetime.datetime.strptime(kr["due_date"], args.date_format).date()
            except ValueError:
                kfails.append(f"due date {kr['due_date']!r} is not a date ({args.date_format})")

        start = current = None
        try:
            start, _ = number(kr["start"])
        except ValueError:
            kunv.append(f"start value {kr['start']!r} is unreadable")
        try:
            current, _ = number(kr["current"])
        except ValueError:
            kunv.append(f"current value {kr['current']!r} is unreadable")
        if kr["start"] == "":
            kunv.append("no start value, so progress cannot be recomputed")
        if kr["current"] == "":
            kunv.append("no current value, so progress cannot be recomputed")

        computed = None
        if target is not None and start is not None:
            if target == start:
                kfails.append(f"target equals the start value ({fmt(target)}), so there is no change to measure")
            elif current is not None:
                computed = (current - start) / (target - start) * 100
        if computed is not None and kr["progress"] != "":
            try:
                stated, _ = number(kr["progress"])
            except ValueError:
                stated = None
                kunv.append(f"stated progress {kr['progress']!r} is unreadable")
            if stated is not None:
                if stated <= 1 and "%" not in kr["progress"] and abs(computed) > 1 + tol and abs(stated * 100 - computed) <= tol:
                    stated = stated * 100
                if abs(stated - computed) > tol:
                    kfails.append(f"progress says {fmt(stated)}% but ({fmt(current)} - {fmt(start)}) / "
                                  f"({fmt(target)} - {fmt(start)}) = {fmt(computed)}%")

        if metrics is not None:
            if not kr["metric"]:
                kunv.append("names no source metric, so the current value is not tied to the source")
            elif norm(kr["metric"]) not in metrics:
                kunv.append(f"metric {kr['metric']!r} is not in {args.metrics.name}")
            elif current is not None:
                sval, sdate, sname = metrics[norm(kr["metric"])]
                if abs(sval - current) > src_tol:
                    when = f" on {sdate}" if sdate else ""
                    kfails.append(f"current says {fmt(current)} but {args.metrics.name} has {sname} = {fmt(sval)}{when}")

        if due and due < asof and (computed is None or computed < 100):
            pct = f" at {fmt(computed)}%" if computed is not None else ""
            info.append(f"{tag}: due {due}, past due on {asof}{pct}")
        for c in ("owner", "due_date"):
            if kr.get("_inherited_" + c):
                info.append(f"{tag}: {c.replace('_', ' ')} taken from its objective")

        if kfails:
            failed_krs.add(tag)
        for f in kfails:
            fails.append(f"FAIL {tag}: {f}")
        for u in kunv:
            unverified.append(f"NOT VERIFIED {tag}: {u}")
        if not kfails and not kunv:
            ok_count += 1
            shown = f"{fmt(computed)}%" if computed is not None else "n/a"
            print(f"ok   {name}: {fmt(target)} {unit}, owner {kr['owner']}, due {kr['due_date']}, progress {shown}")

    for line in fails + unverified:
        print(line)
    for line in info:
        print(f"INFO {line}")
    print(f"{ok_count} of {len(krs)} key results check out")

    if fails:
        print(f"RESULT fail: {len(fails)} problem(s) in {len(failed_krs)} key result(s)")
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked")
        return 2
    if metrics is None:
        print("RESULT not verified: current values not tied to a source; run again with --metrics")
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
