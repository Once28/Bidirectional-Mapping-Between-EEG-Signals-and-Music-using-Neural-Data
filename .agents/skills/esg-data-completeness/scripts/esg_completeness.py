#!/usr/bin/env python3
"""Check an ESG report data file against a disclosure checklist. Read-only.

  esg_completeness.py data.csv checklist.json
  esg_completeness.py data.json checklist.json --threshold 25
  esg_completeness.py data.csv checklist.json --map metric="KPI code" --map site="Facility"
  esg_completeness.py data.csv checklist.json --out .mstack/esg-completeness.json

The data file is long format: one row per metric, period and site (CSV, or JSON as a list of objects or
{"rows": [...]}). Columns are found by common names; --map canonical=header (repeatable) names one the
script missed. Canonical names: metric period site value unit source owner explanation.

The checklist (JSON) says what must be there:
  {"framework": "...", "version": "...", "periods": ["2024", "2025"], "sites": ["North Plant", "South Office"],
   "yoy_threshold_percent": 20,
   "metrics": [{"id": "energy_total", "unit": "MWh", "level": "site"},
               {"id": "employees_total", "unit": "headcount", "level": "group", "yoy_threshold_percent": 10},
               {"id": "climate_policy", "type": "text", "level": "group"}]}
  level "site"  = one row per checklist site; level "group" = one row for the whole company (site blank,
  "group", "all", "total" or "company"). A metric may give its own "periods", "sites", "aliases" (other
  names it is reported under) and a list of accepted units. Any value may be wrapped as {"value": ...}.
  Periods are compared in the order the checklist lists them.

What it checks, for every required metric, period and site:
  present      a row exists (FAIL if missing) and it is reported once (FAIL if twice or more)
  value        not blank (FAIL); a number for numeric metrics (NOT VERIFIED if unreadable)
  unit         present and one the checklist accepts (FAIL); units are compared ignoring case and spaces
  source       present (FAIL if blank)
  owner        present (FAIL if blank)
  change       between consecutive periods, |change| above the threshold needs a filled explanation
               column on the later row (FAIL if none; INFO if explained). A change from 0 counts as above.
               If the two units differ the change is NOT VERIFIED.
Rows for metrics, periods or sites not on the checklist are listed for information and not checked.

It checks completeness against the checklist you give. It does not decide which disclosures a framework
(ESRS, GRI, ISSB or another) requires of you, and it does not check whether a number is right.
Not assurance, legal or reporting advice.

Exit codes: 0 = pass, 1 = fail (missing, duplicated or blank items, wrong unit, unexplained change),
            2 = not verified (an unreadable value, a change it could not compute) or blocked (no data,
                no checklist, columns it cannot map, --out exists). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
DEFAULTS_FILE = HERE.parent / "references" / "defaults.json"

ALIASES = {
    "metric": ["metric", "metric_id", "indicator", "kpi", "datapoint", "data_point", "disclosure", "metric_code"],
    "period": ["period", "year", "fiscal_year", "fy", "reporting_period", "reporting_year"],
    "site": ["site", "facility", "location", "plant", "entity", "site_name"],
    "value": ["value", "amount", "reported_value", "quantity", "figure"],
    "unit": ["unit", "units", "uom", "unit_of_measure"],
    "source": ["source", "data_source", "evidence", "source_document", "source_system"],
    "owner": ["owner", "data_owner", "responsible", "prepared_by", "contact"],
    "explanation": ["explanation", "variance_explanation", "comment", "comments", "note", "notes"],
}
GROUP_NAMES = {"", "group", "all", "total", "company", "entity-wide", "(group)"}
GROUP = "(group)"


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def unit_key(u):
    return re.sub(r"\s+", "", str(u or "")).lower().replace("³", "3").replace("²", "2")


def unwrap(x):
    return x["value"] if isinstance(x, dict) and "value" in x else x


def number(text):
    s = str(text).strip().replace(",", "").replace(" ", "")
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(text)


def map_headers(headers, mapping):
    found, normed = {}, {norm(h): h for h in headers}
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


def read_data(path, mapping):
    """Return (rows as canonical dicts with _where, headers, cols)."""
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("rows") or data.get("data") or []
        items = [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []
        headers = sorted({k for d in items for k in d})
        cols = map_headers(headers, mapping)
        rows = []
        for i, d in enumerate(items, 1):
            r = {c: ("" if d.get(h) is None else str(d.get(h)).strip()) for c, h in cols.items()}
            r["_where"] = f"{path.name} item {i}"
            rows.append(r)
        return rows, headers, cols
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        raw = list(reader)
    cols = map_headers(headers, mapping)
    rows = []
    for i, d in enumerate(raw, 2):
        r = {c: (d.get(h) or "").strip() for c, h in cols.items()}
        r["_where"] = f"{path.name} row {i}"
        rows.append(r)
    return rows, headers, cols


def load_checklist(path, default_threshold):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("the checklist is not a JSON object")
    periods = [str(p).strip() for p in (unwrap(data.get("periods")) or [])]
    sites = [str(s).strip() for s in (unwrap(data.get("sites")) or [])]
    thr = unwrap(data.get("yoy_threshold_percent"))
    thr = Decimal(str(thr)) if thr is not None else default_threshold
    metrics = []
    for m in unwrap(data.get("metrics")) or []:
        if isinstance(m, str):
            m = {"id": m}
        if not isinstance(m, dict) or not str(m.get("id", "")).strip():
            raise ValueError(f"a metric has no id: {m!r}")
        if m.get("required", True) in (False, "false", "no"):
            continue
        units = unwrap(m.get("unit", m.get("units")))
        units = [units] if isinstance(units, str) else list(units or [])
        mt = unwrap(m.get("yoy_threshold_percent"))
        metrics.append({
            "id": str(m["id"]).strip(),
            "names": {str(m["id"]).strip().lower()} | {str(a).strip().lower() for a in m.get("aliases", [])},
            "units": units,
            "text": str(m.get("type", "number")).lower() == "text",
            "group": str(m.get("level", "site")).lower() == "group",
            "periods": [str(p).strip() for p in unwrap(m.get("periods")) or periods],
            "sites": [str(s).strip() for s in unwrap(m.get("sites")) or sites],
            "threshold": Decimal(str(mt)) if mt is not None else thr,
        })
    return data, periods, sites, thr, metrics


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("data", help="the ESG data file: CSV, or JSON rows")
    p.add_argument("checklist", help="the disclosure checklist, JSON")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--threshold", help="year-on-year change in percent that needs an explanation "
                                       "(overrides the checklist; default from references/defaults.json)")
    p.add_argument("--out", help="also write the findings as JSON to this NEW file (refuses to overwrite)")
    args = p.parse_args()

    data_path, check_path = pathlib.Path(args.data), pathlib.Path(args.checklist)
    for path in (data_path, check_path):
        if not path.is_file():
            print(f"blocked: {path} does not exist or is not a file")
            return 2
    if args.out and pathlib.Path(args.out).exists():
        print(f"blocked: {args.out} exists; give a new file name for --out")
        return 2
    mapping = {}
    for m in args.map:
        k, sep, v = m.partition("=")
        if not sep or k.strip() not in ALIASES:
            print(f"blocked: --map {m!r} is not CANON=HEADER with CANON one of: {', '.join(ALIASES)}")
            return 2
        mapping[k.strip()] = v.strip()

    default_thr, thr_note = Decimal("20"), "mstack default"
    try:
        d = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))["yoy_threshold_percent"]
        default_thr, thr_note = Decimal(str(d["value"])), d.get("source", "references/defaults.json")
    except (OSError, ValueError, KeyError, TypeError, InvalidOperation):
        pass
    try:
        raw, periods, sites, thr, metrics = load_checklist(check_path, default_thr)
        if args.threshold is not None:
            thr = Decimal(args.threshold)
            for m in metrics:
                m["threshold"] = thr
    except (OSError, ValueError, InvalidOperation, TypeError) as exc:
        print(f"blocked: cannot read the checklist {check_path}: {exc}")
        return 2
    if not metrics:
        print(f"blocked: the checklist {check_path} lists no required metrics")
        return 2
    no_periods = [m["id"] for m in metrics if not m["periods"]]
    no_sites = [m["id"] for m in metrics if not m["group"] and not m["sites"]]
    if no_periods or no_sites:
        print(f"blocked: the checklist gives no periods for {', '.join(no_periods) or '-'} "
              f"and no sites for {', '.join(no_sites) or '-'}; add \"periods\" and \"sites\"")
        return 2

    try:
        rows, headers, cols = read_data(data_path, mapping)
    except (OSError, UnicodeDecodeError, csv.Error, ValueError) as exc:
        print(f"blocked: cannot read {data_path}: {exc}")
        return 2
    missing_cols = [c for c in ("metric", "period", "value") if c not in cols]
    if missing_cols:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no {', '.join(missing_cols)} column found; name it with --map {missing_cols[0]}=<header>")
        return 2
    if not rows:
        print(f"blocked: no data rows in {data_path}")
        return 2

    fw = unwrap(raw.get("framework")) or "not stated"
    ver = unwrap(raw.get("version")) or "not stated"
    expected = sum(len(m["periods"]) * (1 if m["group"] else len(m["sites"])) for m in metrics)
    print(f"esg data completeness: {len(rows)} rows from {data_path}")
    print(f"checklist: {check_path} (framework: {fw}; version: {ver}); {len(metrics)} metrics, {expected} data points expected")
    print(f"change threshold: {thr}% ({'--threshold' if args.threshold else 'checklist' if raw.get('yoy_threshold_percent') is not None else thr_note})")
    absent = [c for c in ("site", "unit", "source", "owner", "explanation") if c not in cols]
    if absent:
        print(f"columns not found: {', '.join(absent)} (every row counts as blank for them)")

    by_name = {}
    for m in metrics:
        for n in m["names"]:
            by_name[n] = m
    index, extra = {}, []
    for r in rows:
        m = by_name.get(r.get("metric", "").lower())
        period, site = r.get("period", ""), r.get("site", "")
        if m is None:
            extra.append(f"{r['_where']}: metric {r.get('metric') or '(blank)'} is not on the checklist, not checked")
            continue
        if m["group"]:
            if site.lower() not in GROUP_NAMES:
                extra.append(f"{r['_where']}: {m['id']} is one value for the whole company, but this row is for "
                             f"site {site}; not checked")
                continue
            site = GROUP
        if period not in m["periods"] or (site != GROUP and site not in m["sites"]):
            extra.append(f"{r['_where']}: {m['id']} {period or '(no period)'} {site or '(no site)'} "
                         "is outside the checklist's periods or sites, not checked")
            continue
        index.setdefault((m["id"], period, site), []).append(r)

    fails, unverified, warns, info, complete = [], [], [], [], []
    findings = []

    def add(kind, metric, period, site, text):
        line = f"{metric} {period} {site}: {text}"
        {"fail": fails, "not verified": unverified, "warn": warns, "info": info}[kind].append(line)
        findings.append({"state": kind, "metric": metric, "period": period, "site": site, "finding": text})

    for m in metrics:
        site_list = [GROUP] if m["group"] else m["sites"]
        bad_before = len(fails) + len(unverified)
        for site in site_list:
            values = {}
            for period in m["periods"]:
                found = index.get((m["id"], period, site), [])
                if not found:
                    add("fail", m["id"], period, site, "missing: no row")
                    continue
                if len(found) > 1:
                    add("fail", m["id"], period, site,
                        f"reported {len(found)} times ({'; '.join(r['_where'] for r in found)})")
                    continue
                r = found[0]
                blanks = [c for c in ("source", "owner") if not r.get(c)]
                val = r.get("value", "")
                if not val:
                    blanks.insert(0, "value")
                if not m["text"] and not r.get("unit"):
                    blanks.append("unit")
                if blanks:
                    add("fail", m["id"], period, site, f"blank {', '.join(blanks)} ({r['_where']})")
                if m["units"] and r.get("unit") and unit_key(r["unit"]) not in {unit_key(u) for u in m["units"]}:
                    add("fail", m["id"], period, site,
                        f"unit {r['unit']}, the checklist expects {' or '.join(m['units'])} ({r['_where']})")
                if m["text"] or not val:
                    continue
                try:
                    values[period] = (number(val), r)
                except ValueError:
                    add("not verified", m["id"], period, site, f"value {val!r} is not a number ({r['_where']})")
            if m["text"]:
                continue
            for p1, p2 in zip(m["periods"], m["periods"][1:]):
                if p1 not in values or p2 not in values:
                    continue
                (v1, r1), (v2, r2) = values[p1], values[p2]
                where = f"{p1} to {p2}"
                if unit_key(r1.get("unit")) != unit_key(r2.get("unit")):
                    add("not verified", m["id"], where, site,
                        f"change not computed: units differ ({r1.get('unit') or 'blank'} vs {r2.get('unit') or 'blank'})")
                    continue
                if v1 == 0:
                    if v2 == 0:
                        continue
                    pct, shown = None, "from 0"
                else:
                    pct = (v2 - v1) / abs(v1) * 100
                    shown = f"{pct:+.1f}%"
                if pct is not None and abs(pct) <= m["threshold"]:
                    continue
                text = f"{v1} to {v2} ({shown}), above the {m['threshold']}% threshold"
                if r2.get("explanation"):
                    add("info", m["id"], where, site, f"{text}; explained: {r2['explanation']}")
                else:
                    add("fail", m["id"], where, site, f"{text}, with no explanation ({r2['_where']})")
        if len(fails) + len(unverified) == bad_before:
            complete.append(f"{m['id']}: {len(m['periods'])} period(s) x {len(site_list)} site(s) complete")

    known = set(sites) | {s for m in metrics for s in m["sites"]}
    for site in sorted({r.get("site", "") for r in rows if r.get("site", "").lower() not in GROUP_NAMES} - known):
        warns.append(f"site {site!r} appears in the data but not in the checklist's sites")
    print(f"metrics complete: {len(complete)} of {len(metrics)}")
    for x in complete:
        print(f"  ok   {x}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    for x in extra:
        print(f"INFO {x}")
    print("note: completeness is checked against this checklist only; whether the checklist matches a "
          "framework, and whether the numbers are right, is not checked")
    if args.out:
        out = pathlib.Path(args.out)
        try:
            with open(out, "x", encoding="utf-8") as fh:
                json.dump({"data": str(data_path), "checklist": str(check_path), "framework": fw, "version": ver,
                           "threshold_percent": str(thr), "findings": findings}, fh, indent=2)
            print(f"findings written to {out}")
        except FileExistsError:
            print(f"blocked: {out} exists; give a new file name for --out")
            return 2
        except OSError as exc:
            print(f"blocked: cannot write {out}: {exc}")
            return 2
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; this is not a pass")
        return 2
    print(f"RESULT pass: {expected} data points present with value, unit, source and owner; changes within threshold or explained")
    return 0


if __name__ == "__main__":
    sys.exit(main())
