#!/usr/bin/env python3
"""Check a rating or underwriting rule table: every combination of its keys must match exactly one rule. Read-only.

  policy_rule_check.py rules.csv --spec spec.json
  policy_rule_check.py rules.csv --band age=18:80 --band sum_insured=0:2000000 --key region=north,south --key cover
  policy_rule_check.py rules.csv --spec spec.json --upper exclusive --out findings.csv

The table is a CSV with one row per rule. Two kinds of key are checked:
  numeric bands     a pair of columns <name>_min and <name>_max (also _from/_to, _low/_high, _lo/_hi).
                    A blank min or max means open on that side (it reaches the edge of the range).
  categorical keys  a column named with --key (or in the spec). A cell can hold one value, several values
                    split by | or ; or a wildcard (*, any, all, or blank) meaning every value.
Every other column (rule id, premium, rate, outcome) is the rule's result and is not checked.

What it checks:
  gaps       a combination of values that no rule matches (FAIL)
  overlaps   a combination that two or more rules match; it says when they give the same result (FAIL)
  rules      a band whose min is above its max, a value not in the declared list, a duplicate rule id (FAIL)
  ranges     a band or key with no declared range or value list is taken from the rules themselves; then the
             edges (values below the lowest band, a region no rule names) cannot be checked (NOT VERIFIED)

Bounds: --upper inclusive (default) means a band 18-25 covers 25 and the next band starts at 26 when the
step is 1. --upper exclusive means 0-500000 stops just below 500000 and the next band starts at 500000.
--step (default 1) is the smallest unit of a band under inclusive bounds; set it per band in the spec.

Spec file (JSON):
  {"id": "rule_id", "upper": "inclusive",
   "bands": {"age": {"min": "18", "max": "80", "step": "1"}, "sum_insured": {"min": "0", "max": "2000000",
             "upper": "exclusive"}},
   "keys": {"region": ["north", "south"], "cover": ["basic", "plus"]}}
references/example-spec.json shows the format with made-up values.

--out writes every gap and overlap to a NEW CSV; it refuses to overwrite a file. The rules file is never changed.
This checks the table's own logic. It does not check rates against a filed rate plan or any regulator's rules.

Exit codes: 0 = pass (every combination matches one rule), 1 = fail (a gap, an overlap or a broken rule),
            2 = not verified (a range taken from the rules, an unreadable bound, too many combinations)
                or blocked (no file, no rules, no key columns found). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
CONVENTIONS = HERE.parent / "references" / "conventions.json"

DEFAULTS = {
    "band_suffixes": [["_min", "_max"], ["_from", "_to"], ["_low", "_high"], ["_lo", "_hi"]],
    "wildcards": ["*", "any", "all", ""],
    "separators": ["|", ";"],
    "id_columns": ["rule_id", "rule", "id", "rule_no", "rule_number"],
    "max_cells": 200000,
}


def load_conventions():
    conv = dict(DEFAULTS)
    try:
        data = json.loads(CONVENTIONS.read_text(encoding="utf-8"))
        for key in DEFAULTS:
            if key in data and "value" in data[key]:
                conv[key] = data[key]["value"]
    except (OSError, ValueError):
        pass
    return conv


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def num(text):
    """Decimal, None for blank, ValueError if unreadable."""
    s = "" if text is None else str(text).strip().replace(",", "").replace("_", "")
    if s == "":
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(text)


def show(d):
    s = format(d.normalize(), "f") if d == d.to_integral_value() else format(d, "f")
    return s


def blocked(msg):
    print(f"blocked: {msg}")
    sys.exit(2)


def parse_pairs(items, label):
    out = {}
    for item in items or []:
        name, _, rest = item.partition("=")
        if not name.strip():
            blocked(f"--{label} {item!r} has no name")
        out[norm(name)] = rest.strip()
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rules", help="CSV of rules, one row per rule")
    ap.add_argument("--spec", help="JSON file with the bands, keys and their full ranges")
    ap.add_argument("--band", action="append", help="name=min:max, the full range of a numeric band (repeatable)")
    ap.add_argument("--key", action="append", help="name=v1,v2,... a categorical key and its values; name alone "
                                                    "takes the values from the rules (repeatable)")
    ap.add_argument("--id", help="the rule id column (default: found by name)")
    ap.add_argument("--upper", choices=["inclusive", "exclusive"], help="how band max values work (default inclusive)")
    ap.add_argument("--step", default=None, help="smallest unit of a band under inclusive bounds (default 1)")
    ap.add_argument("--max-cells", type=int, default=None, help="largest number of combinations to check")
    ap.add_argument("--show", type=int, default=25, help="how many gaps and overlaps to print (default 25)")
    ap.add_argument("--out", help="write every finding to this NEW CSV (refuses to overwrite)")
    args = ap.parse_args()
    conv = load_conventions()

    path = pathlib.Path(args.rules)
    if not path.exists():
        blocked(f"{path} does not exist")
    if args.out and pathlib.Path(args.out).exists():
        blocked(f"{args.out} already exists; give a new file name for --out")

    spec = {}
    if args.spec:
        try:
            spec = json.loads(pathlib.Path(args.spec).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            blocked(f"cannot read spec {args.spec}: {exc}")
    upper_default = args.upper or spec.get("upper", "inclusive")
    if upper_default not in ("inclusive", "exclusive"):
        blocked(f"upper must be inclusive or exclusive, not {upper_default!r}")
    max_cells = args.max_cells or int(spec.get("max_cells", conv["max_cells"]))

    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = [r for r in reader if any((v or "").strip() for v in r.values())]
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        blocked(f"cannot read {path}: {exc}")
    if not rows:
        blocked(f"no rules in {path}")
    col = {norm(h): h for h in headers}

    # Bands: from spec, --band, and any min/max column pair in the file.
    band_spec = {norm(k): dict(v) for k, v in (spec.get("bands") or {}).items()}
    for name, rng in parse_pairs(args.band, "band").items():
        lo, _, hi = rng.partition(":")
        band_spec.setdefault(name, {}).update({"min": lo, "max": hi})
    band_cols = {}
    for h in col:
        for lo_s, hi_s in conv["band_suffixes"]:
            if h.endswith(lo_s) and h[: -len(lo_s)] + hi_s in col:
                band_cols.setdefault(h[: -len(lo_s)], (col[h], col[h[: -len(lo_s)] + hi_s]))
    for name in band_spec:
        if name not in band_cols:
            blocked(f"band {name!r} has no column pair such as {name}_min and {name}_max; columns seen: "
                    f"{', '.join(headers)}")

    key_spec = {norm(k): list(v) if v is not None else None for k, v in (spec.get("keys") or {}).items()}
    for name, vals in parse_pairs(args.key, "key").items():
        key_spec[name] = [v.strip() for v in vals.split(",") if v.strip()] or None
    for name in key_spec:
        if name not in col:
            blocked(f"key {name!r} is not a column; columns seen: {', '.join(headers)}")
    if not band_cols and not key_spec:
        blocked("no keys found: no <name>_min/<name>_max column pairs and no --key; columns seen: "
                + ", ".join(headers))

    id_col = col.get(norm(args.id or spec.get("id") or "")) if (args.id or spec.get("id")) else None
    if (args.id or spec.get("id")) and not id_col:
        blocked(f"id column {args.id or spec.get('id')!r} not found")
    if not id_col:
        id_col = next((col[c] for c in conv["id_columns"] if c in col), None)
    used = {c for pair in band_cols.values() for c in pair} | {col[k] for k in key_spec} | {id_col}
    result_cols = [h for h in headers if h not in used]

    wild = {w.lower() for w in conv["wildcards"]}
    seps = conv["separators"]
    fails, notver, warns = [], [], []

    def rid(i, row):
        return (row.get(id_col) or "").strip() if id_col and (row.get(id_col) or "").strip() else f"row {i + 2}"

    ids = [rid(i, r) for i, r in enumerate(rows)]
    seen = {}
    for x in ids:
        seen[x] = seen.get(x, 0) + 1
    for x, n in seen.items():
        if n > 1:
            fails.append(f"FAIL duplicate rule id {x} ({n} rows)")

    # Numeric bands -> half-open [a, b) per rule.
    dims, ok_rules = [], set(range(len(rows)))
    for name, (c_lo, c_hi) in sorted(band_cols.items()):
        bs = band_spec.get(name, {})
        upper = bs.get("upper", upper_default)
        try:
            step = num(bs.get("step", args.step or spec.get("step") or "1")) or Decimal(1)
        except ValueError:
            blocked(f"step for {name} is not a number")
        lift = step if upper == "inclusive" else Decimal(0)
        spans = {}
        for i, r in enumerate(rows):
            try:
                lo, hi = num(r.get(c_lo)), num(r.get(c_hi))
            except ValueError as exc:
                notver.append(f"NOT VERIFIED rule {ids[i]}: unreadable {name} bound {exc.args[0]!r}; rule left out")
                ok_rules.discard(i)
                continue
            if lo is not None and hi is not None and lo > hi:
                fails.append(f"FAIL rule {ids[i]}: {name} min {show(lo)} is above max {show(hi)}")
                ok_rules.discard(i)
                continue
            spans[i] = (lo, None if hi is None else hi + lift)
        if upper == "inclusive":
            his_raw = {b - lift for _, b in spans.values() if b is not None}
            if any(a in his_raw for a, _ in spans.values() if a is not None):
                warns.append(f"WARN {name}: some bands end where the next one starts; with --upper inclusive that "
                             f"value is in both. If a band stops just below its max, run with --upper exclusive")
        try:
            dmin, dmax = num(bs.get("min")), num(bs.get("max"))
        except ValueError:
            blocked(f"range of {name} is not a number")
        given = dmin is not None and dmax is not None
        los = [a for a, _ in spans.values() if a is not None]
        his = [b for _, b in spans.values() if b is not None]
        if dmin is None:
            dmin = min(los) if los else None
        if dmax is None:
            dmax = (max(his) - lift) if his else None
        if dmin is None or dmax is None:
            notver.append(f"NOT VERIFIED {name}: no range given and every band is open; give --band {name}=min:max")
            continue
        if not given:
            notver.append(f"NOT VERIFIED {name}: no full range given, so values outside {show(dmin)} to "
                          f"{show(dmax)} were not checked; give --band {name}=min:max")
        end = dmax + lift
        for i, (a, b) in list(spans.items()):
            if (a is not None and a < dmin) or (b is not None and b > end):
                warns.append(f"WARN rule {ids[i]}: {name} band reaches outside the range {show(dmin)} to {show(dmax)}")
            spans[i] = (dmin if a is None else max(a, dmin), end if b is None else min(b, end))
        points = sorted({dmin, end} | {p for ab in spans.values() for p in ab if dmin <= p <= end})
        cells = [(points[k], points[k + 1]) for k in range(len(points) - 1) if points[k] < points[k + 1]]
        masks = []
        for a, b in cells:
            m = 0
            for i, (ra, rb) in spans.items():
                if i in ok_rules and ra <= a and b <= rb:
                    m |= 1 << i
            masks.append(m)

        def label(a, b, name=name, upper=upper, step=step):
            if upper == "inclusive":
                hi = b - step
                return f"{name} {show(a)}" if hi == a else f"{name} {show(a)} to {show(hi)}"
            return f"{name} {show(a)} up to {show(b)}"
        dims.append({"name": name, "kind": "band", "cells": cells, "masks": masks, "label": label})

    # Categorical keys.
    cat_dims = []
    for name in sorted(key_spec):
        c = col[name]
        declared = key_spec[name]
        per_rule, values = {}, []
        for i, r in enumerate(rows):
            raw = (r.get(c) or "").strip()
            if raw.lower() in wild:
                per_rule[i] = None
                continue
            parts = [raw]
            for s in seps:
                parts = [p for q in parts for p in q.split(s)]
            parts = [p.strip() for p in parts if p.strip()]
            per_rule[i] = set(p.lower() for p in parts)
            for p in parts:
                if p.lower() not in [v.lower() for v in values]:
                    values.append(p)
        if declared:
            known = {v.lower() for v in declared}
            for i, vs in per_rule.items():
                for v in sorted(vs or ()):
                    if v not in known:
                        fails.append(f"FAIL rule {ids[i]}: {name} value {v!r} is not in the declared list "
                                     f"({', '.join(declared)})")
            values = list(declared)
        elif values:
            notver.append(f"NOT VERIFIED {name}: no value list given, so a {name} that no rule names was not "
                          f"checked; values seen: {', '.join(values)}; give --key {name}=v1,v2")
        if not values:
            notver.append(f"NOT VERIFIED {name}: every rule uses a wildcard and no value list was given")
            continue
        masks = []
        for v in values:
            m = 0
            for i, vs in per_rule.items():
                if i in ok_rules and (vs is None or v.lower() in vs):
                    m |= 1 << i
            masks.append(m)
        cat_dims.append({"name": name, "kind": "key", "cells": values, "masks": masks,
                         "label": lambda v, name=name: f"{name} {v}"})

    order = cat_dims + dims  # numeric bands last, so runs along a band can be merged
    total = 1
    for d in order:
        total *= max(1, len(d["cells"]))
    print(f"Checked {path.name}: {len(rows)} rules; bands: {', '.join(d['name'] for d in dims) or 'none'}; "
          f"keys: {', '.join(d['name'] for d in cat_dims) or 'none'}; result columns: "
          f"{', '.join(result_cols) or 'none'}")
    for d in order:
        if d["kind"] == "band":
            print(f"  {d['name']}: {len(d['cells'])} slices between band edges")
        else:
            print(f"  {d['name']}: {len(d['cells'])} values ({', '.join(d['cells'])})")
    print(f"  combinations checked: {total}")

    gaps, overlaps = [], []
    if not order:
        pass
    elif total > max_cells:
        notver.append(f"NOT VERIFIED coverage: {total} combinations is more than --max-cells {max_cells}; "
                      f"split the table or raise the limit")
    else:
        full = (1 << len(rows)) - 1
        findings = []

        def walk(k, mask, labels, idx):
            if k == len(order):
                findings.append((tuple(idx), labels, mask))
                return
            d = order[k]
            for j, m in enumerate(d["masks"]):
                cell = d["cells"][j]
                lab = d["label"](*cell) if d["kind"] == "band" else d["label"](cell)
                walk(k + 1, mask & m, labels + [lab], idx + [j])
        walk(0, full, [], [])
        last = order[-1]
        merged = []
        for idx, labels, mask in findings:
            n = bin(mask).count("1")
            if n == 1:
                continue
            if merged and last["kind"] == "band" and merged[-1]["mask"] == mask \
                    and merged[-1]["idx"][:-1] == idx[:-1] and merged[-1]["j1"] == idx[-1] - 1:
                merged[-1]["j1"] = idx[-1]
                continue
            merged.append({"idx": idx, "labels": labels, "mask": mask, "j0": idx[-1], "j1": idx[-1]})
        for f in merged:
            labels = list(f["labels"])
            if last["kind"] == "band":
                a = last["cells"][f["j0"]][0]
                b = last["cells"][f["j1"]][1]
                labels[-1] = last["label"](a, b)
            where = ", ".join(labels)
            who = [i for i in range(len(rows)) if f["mask"] >> i & 1]
            if not who:
                gaps.append((where, []))
            else:
                same = len({tuple((rows[i].get(c) or "").strip() for c in result_cols) for i in who}) == 1
                overlaps.append((where, who, same))
        for where, _ in gaps[: args.show]:
            fails.append(f"FAIL gap: no rule for {where}")
        if len(gaps) > args.show:
            fails.append(f"FAIL gap: {len(gaps) - args.show} more gaps not printed (use --show or --out)")
        for where, who, same in overlaps[: args.show]:
            note = " (same result)" if same and result_cols else ""
            fails.append(f"FAIL overlap: {where} matches rules {', '.join(ids[i] for i in who)}{note}")
        if len(overlaps) > args.show:
            fails.append(f"FAIL overlap: {len(overlaps) - args.show} more overlaps not printed (use --show or --out)")

    if args.out:
        with open(args.out, "x", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["finding", "where", "rules"])
            for where, _ in gaps:
                w.writerow(["gap", where, ""])
            for where, who, _ in overlaps:
                w.writerow(["overlap", where, " ".join(ids[i] for i in who)])
        print(f"Wrote {len(gaps) + len(overlaps)} findings to {args.out}")

    for line in warns + fails + notver:
        print(line)
    print(f"Summary: {len(gaps)} gaps, {len(overlaps)} overlaps, {len(fails)} failures, {len(notver)} not verified")
    if fails:
        first = fails[0][5:]
        print(f"RESULT fail: {len(fails)} problem(s); first: {first}")
        sys.exit(1)
    if notver:
        print(f"RESULT not verified: {notver[0][13:]}")
        sys.exit(2)
    print("RESULT pass")
    sys.exit(0)


if __name__ == "__main__":
    main()
