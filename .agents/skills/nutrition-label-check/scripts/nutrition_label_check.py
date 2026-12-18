#!/usr/bin/env python3
"""Check nutrition panels by arithmetic: calories from fat, carbohydrate and protein, percent daily values,
rounding of declared values, and declared allergens against the ingredient list. Read-only.

  nutrition_label_check.py labels.json
  nutrition_label_check.py labels.json --table US-2016-adult --rules US-FDA-101.9 --allergens US-FALCPA-2023
  nutrition_label_check.py labels.json --dv-file my-dv.json --kcal-tolerance-pct 5

Labels file (JSON): one label object, a list of them, or {"labels": [...]}. A label has:
  name          product name
  declared      the values on the pack per serving: {"calories": 180, "total_fat": 7, "sodium": 95, ...};
                a value may be text such as "<1" or "<5"
  analysed      optional unrounded values (lab or recipe), same keys; used for rounding and for calories
  percent_dv    optional declared percent daily values: {"total_fat": 9, "sodium": 4}
  dv_table      optional name of the daily value table (else --table)
  ingredients   the ingredient list as printed (text)
  contains      the declared allergens as a list, e.g. ["milk", "tree nuts"]; [] means "declares none"

What it checks, per label:
  calories    9 x fat + 4 x carbohydrate + 4 x protein (factors in references/energy-factors.json), from the
              analysed values when given, else the declared ones; the declared calories may differ by the larger
              of --kcal-tolerance-pct of the recomputed figure and --kcal-tolerance kcal
  percent DV  declared amount (or analysed amount) / daily value x 100, rounded to a whole percent, against the
              declared percent; the daily values come from a named, dated table in references/daily-values.json
  rounding    with analysed values: the declared value is the analysed one rounded by the rule set's bands;
              without: the declared value is one the bands could produce (fat 2.3 g is not, 2.5 g is)
  allergens   allergen groups whose example words appear in the ingredients but not in "contains" fail;
              declared allergens not found in the ingredients are a warning

The rule sets shipped in references/ are examples written from memory (verified false); the script prints which
set and version it used. It is arithmetic against those tables, not regulatory advice; a qualified person signs off.

Exit codes: 0 = pass, 1 = fail (calories off, wrong percent DV, a declared value the rounding rules cannot
            produce, an allergen in the ingredients that is not declared),
            2 = not verified (a nutrient with no daily value, a missing macro for calories, an unreadable value,
                no ingredient list or no allergen statement) or blocked (no file, not JSON, no labels, unknown
                table or rule set). The last line printed is the result.
"""
import argparse
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
REF = HERE.parent / "references"
MACROS = ["total_fat", "total_carbohydrate", "protein"]


class Blocked(Exception):
    pass


def load_json(path, what):
    p = pathlib.Path(path)
    if not p.exists():
        raise Blocked(f"{what} {p} does not exist")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise Blocked(f"{what} {p} is not readable JSON ({exc})")


def num(value):
    """Return ('num', Decimal) or ('lt', Decimal) for "<1"; raise ValueError if unreadable."""
    if isinstance(value, bool) or value is None:
        raise ValueError(value)
    s = str(value).strip().lower()
    s = re.sub(r"\s*(kcal|cal|mg|mcg|g|%)$", "", s).strip()
    kind = "num"
    m = re.match(r"^(<|less than)\s*(.+)$", s)
    if m:
        kind, s = "lt", m.group(2).strip()
        s = re.sub(r"\s*(mg|mcg|g)$", "", s)
    try:
        return kind, Decimal(s)
    except InvalidOperation:
        raise ValueError(value)


def fmt(d):
    if isinstance(d, tuple):
        return ("<" + fmt(d[1])) if d[0] == "lt" else fmt(d[1])
    s = format(d.normalize(), "f")
    return s


def round_by(bands, value):
    """Apply rounding bands to an unrounded Decimal. Returns ('num', x) or ('lt', x)."""
    for band in bands:
        below = band.get("below")
        if below is not None and not value < Decimal(str(below)):
            continue
        if "show" in band:
            return num(band["show"])
        step = Decimal(str(band["step"]))
        return "num", ((value / step).quantize(Decimal("1"), ROUND_HALF_UP) * step).normalize()
    return "num", value


def same(a, b):
    return a[0] == b[0] and a[1] == b[1]


def pct_round(x):
    return x.quantize(Decimal("1"), ROUND_HALF_UP)


def pick(container, name, what, default):
    sets = container.get("sets") or container.get("tables") or {}
    key = name or default
    if key not in sets:
        raise Blocked(f"{what} '{key}' is not in the file; known: {', '.join(sorted(sets)) or 'none'}")
    return key, sets[key]


def labels_from(data):
    if isinstance(data, dict) and isinstance(data.get("labels"), list):
        return data["labels"]
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and "declared" in data:
        return [data]
    return []


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("labels", help="JSON file with one or more nutrition labels")
    ap.add_argument("--table", help="daily value table name (default: the first in the file, or a label's dv_table)")
    ap.add_argument("--rules", help="rounding rule set name (default: the first in the file)")
    ap.add_argument("--allergens", help="allergen set name (default: the first in the file)")
    ap.add_argument("--dv-file", default=str(REF / "daily-values.json"))
    ap.add_argument("--rules-file", default=str(REF / "rounding-rules.json"))
    ap.add_argument("--allergen-file", default=str(REF / "allergens.json"))
    ap.add_argument("--energy-file", default=str(REF / "energy-factors.json"))
    ap.add_argument("--kcal-tolerance-pct", help="percent of the recomputed calories (default from energy file)")
    ap.add_argument("--kcal-tolerance", help="kcal allowed either way (default from energy file)")
    args = ap.parse_args()

    try:
        dvdata = load_json(args.dv_file, "daily value file")
        rdata = load_json(args.rules_file, "rounding rules file")
        adata = load_json(args.allergen_file, "allergen file")
        edata = load_json(args.energy_file, "energy factor file")
        data = load_json(args.labels, "labels file")
        labels = labels_from(data)
        if not labels or not all(isinstance(x, dict) for x in labels):
            raise Blocked(f"no labels found in {args.labels}; expected a label object, a list, or {{\"labels\": [...]}}")
        default_table = next(iter(dvdata.get("tables", {})), None)
        rname, rset = pick(rdata, args.rules, "rounding rule set", next(iter(rdata.get("sets", {})), None))
        aname, aset = pick(adata, args.allergens, "allergen set", next(iter(adata.get("sets", {})), None))
        tables = {}
        for lab in labels:
            tname = args.table or lab.get("dv_table") or default_table
            if tname not in tables:
                tables[tname] = pick(dvdata, tname, "daily value table", default_table)[1]
        factors = {k: Decimal(str(v["value"])) for k, v in edata["factors"].items()}
        tol_pct = Decimal(str(args.kcal_tolerance_pct or edata["tolerance"]["percent"]["value"]))
        tol_kcal = Decimal(str(args.kcal_tolerance or edata["tolerance"]["kcal"]["value"]))
    except Blocked as exc:
        print(f"blocked: {exc}")
        return 2
    except (KeyError, InvalidOperation, TypeError, ValueError) as exc:
        print(f"blocked: a reference file is missing a field or has a bad number ({exc})")
        return 2

    rules = rset.get("nutrients", {})
    groups = aset.get("groups", {})
    unverified = [n for n, s in (("rounding rules " + rname, rset), ("allergens " + aname, aset)) if not s.get("verified")]
    unverified += [f"daily values {t}" for t, s in tables.items() if not s.get("verified")]
    print(f"checking {len(labels)} label(s) from {args.labels}")
    print(f"rule sets: daily values {', '.join(sorted(tables))}; rounding {rname}; allergens {aname}; "
          f"energy {'/'.join(fmt(factors[m]) for m in MACROS)} (fat/carbohydrate/protein)")
    if unverified:
        print(f"NOTE unverified reference values (from memory, not the primary source): {'; '.join(unverified)}")
    print(f"calorie tolerance: the larger of {fmt(tol_pct)}% and {fmt(tol_kcal)} kcal")

    fails, nv, warns = [], [], []
    passed = 0
    for i, lab in enumerate(labels, 1):
        name = str(lab.get("name") or f"label {i}")
        bad_before, nv_before = len(fails), len(nv)
        declared = lab.get("declared") or {}
        analysed = lab.get("analysed") or {}
        table = tables[args.table or lab.get("dv_table") or default_table]
        dv = {k: Decimal(str(v["value"])) for k, v in table.get("nutrients", {}).items()}
        print(f"\n== {name}")
        shape = [k for k, v in (("declared", declared), ("analysed", analysed),
                                ("percent_dv", lab.get("percent_dv") or {})) if not isinstance(v, dict)]
        if shape:
            nv.append(f"{name}: {', '.join(shape)} is not an object of nutrient: value")
            print(f"  NOT VERIFIED {', '.join(shape)} is not an object of nutrient: value; label not checked")
            continue
        if not declared:
            nv.append(f"{name}: no declared values")
            print(f"  NOT VERIFIED no declared values")
            continue

        dec, ana = {}, {}
        for src, dst, label in ((declared, dec, "declared"), (analysed, ana, "analysed")):
            for k, v in src.items():
                try:
                    dst[k] = num(v)
                except ValueError:
                    nv.append(f"{name}: unreadable {label} {k} {v!r}")
                    print(f"  NOT VERIFIED unreadable {label} value {k} = {v!r}")

        # rounding
        for k, d in dec.items():
            if k not in rules:
                print(f"  info  {k}: no rounding rule in {rname}; rounding not checked")
                continue
            bands = rules[k]["value"]
            if k in ana and ana[k][0] == "num":
                want = round_by(bands, ana[k][1])
                if same(want, d):
                    print(f"  ok    {k} {fmt(d)} = analysed {fmt(ana[k][1])} rounded")
                else:
                    fails.append(f"{name}: {k} declared {fmt(d)}, analysed {fmt(ana[k][1])} rounds to {fmt(want)}")
                    print(f"  FAIL  {k} declared {fmt(d)}; analysed {fmt(ana[k][1])} rounds to {fmt(want)} under {rname}")
            elif d[0] == "lt":
                shows = [num(b["show"]) for b in bands if "show" in b]
                if any(same(s, d) for s in shows):
                    print(f"  ok    {k} {fmt(d)} is a form the rules allow")
                else:
                    fails.append(f"{name}: {k} declared {fmt(d)} is not a form {rname} allows")
                    print(f"  FAIL  {k} declared {fmt(d)} is not a form {rname} allows")
            else:
                want = round_by(bands, d[1])
                if same(want, d):
                    print(f"  ok    {k} {fmt(d)} is a value the rounding rules can produce")
                else:
                    fails.append(f"{name}: {k} declared {fmt(d)} is not a rounded value (would round to {fmt(want)})")
                    print(f"  FAIL  {k} declared {fmt(d)} is not a value {rname} can produce; it would round to {fmt(want)}")

        # calories
        base = {m: (ana.get(m) or dec.get(m)) for m in MACROS}
        missing = [m for m in MACROS if base[m] is None]
        if "calories" not in dec:
            nv.append(f"{name}: no declared calories")
            print("  NOT VERIFIED calories: none declared")
        elif dec["calories"][0] != "num":
            nv.append(f"{name}: calories declared as {fmt(dec['calories'])}")
            print(f"  NOT VERIFIED calories declared as {fmt(dec['calories'])}")
        elif missing:
            nv.append(f"{name}: calories not recomputed, missing {', '.join(missing)}")
            print(f"  NOT VERIFIED calories: missing {', '.join(missing)}")
        else:
            parts = []
            total = Decimal(0)
            for m in MACROS:
                kind, v = base[m]
                if kind == "lt":
                    v = Decimal(0)
                    warns.append(f"{name}: {m} declared {fmt(base[m])}, counted as 0 for calories")
                total += v * factors[m]
                parts.append(f"{fmt(factors[m])} x {fmt(v)}")
            got = dec["calories"][1]
            allow = max(tol_kcal, (total * tol_pct / 100))
            diff = got - total
            where = "analysed" if all(m in ana for m in MACROS) else "declared"
            line = f"calories declared {fmt(got)}, recomputed {' + '.join(parts)} = {fmt(total)} from {where} values"
            if abs(diff) <= allow:
                print(f"  ok    {line}; off by {fmt(diff)}, within {fmt(allow.quantize(Decimal('0.1')))}")
            else:
                fails.append(f"{name}: calories declared {fmt(got)}, recomputed {fmt(total)} (off by {fmt(diff)})")
                print(f"  FAIL  {line}; off by {fmt(diff)}, more than {fmt(allow.quantize(Decimal('0.1')))}")

        # percent daily value
        for k, p in (lab.get("percent_dv") or {}).items():
            try:
                pk = num(p)
            except ValueError:
                nv.append(f"{name}: unreadable percent DV for {k} {p!r}")
                print(f"  NOT VERIFIED unreadable percent DV {k} = {p!r}")
                continue
            if k not in dv:
                nv.append(f"{name}: {k} has a percent DV but no daily value in the table")
                print(f"  NOT VERIFIED {k}: no daily value in the table, percent not checked")
                continue
            amounts = [x for x in (ana.get(k), dec.get(k)) if x is not None]
            if not amounts:
                nv.append(f"{name}: {k} has a percent DV but no amount")
                print(f"  NOT VERIFIED {k}: percent DV given but no amount declared")
                continue
            options, ok = [], False
            for kind, v in amounts:
                raw = v / dv[k] * 100
                want = pct_round(raw)
                options.append(("num", want))
                if pk[0] == "lt":
                    ok = ok or raw < pk[1]
                elif kind == "lt":
                    ok = ok or pk[1] <= want
                else:
                    ok = ok or pk[1] == want
            if ok:
                print(f"  ok    {k} {fmt(pk)}% of daily value {fmt(dv[k])}")
            else:
                want = ", ".join(sorted({fmt(o) for o in options}))
                fails.append(f"{name}: {k} percent DV declared {fmt(pk)}%, expected {want}% "
                             f"({fmt(amounts[-1][1])} / {fmt(dv[k])})")
                print(f"  FAIL  {k} percent DV declared {fmt(pk)}%, expected {want}% from {fmt(amounts[-1][1])} / {fmt(dv[k])}")

        # allergens
        text = str(lab.get("ingredients") or "").lower()
        if not text.strip():
            nv.append(f"{name}: no ingredient list, allergens not checked")
            print("  NOT VERIFIED allergens: no ingredient list")
        elif not isinstance(lab.get("contains"), list):
            nv.append(f"{name}: no allergen statement ('contains' list), allergens not checked")
            print("  NOT VERIFIED allergens: no 'contains' list given ([] means the label declares none)")
        else:
            found = {}
            for gname, g in groups.items():
                t = text
                for ex in g.get("except", []):
                    t = t.replace(ex.lower(), " ")
                for w in g.get("words", []):
                    seen = found.get(gname, [])
                    if any(w.lower().startswith(s.lower()) for s in seen):
                        continue
                    if re.search(r"\b" + re.escape(w.lower()) + r"(e?s)?\b", t):
                        found.setdefault(gname, []).append(w)
            declared_groups, unknown = set(), []
            for c in lab["contains"]:
                c2 = str(c).strip().lower()
                hit = [gn for gn, g in groups.items()
                       if c2 == gn or c2 in [n.lower() for n in g.get("names", [])] or c2 in g.get("words", [])]
                if hit:
                    declared_groups.update(hit)
                else:
                    unknown.append(str(c))
            for gname in sorted(found):
                if gname in declared_groups:
                    print(f"  ok    allergen {gname} declared (ingredients: {', '.join(found[gname])})")
                else:
                    fails.append(f"{name}: {gname} in the ingredients ({', '.join(found[gname])}) but not declared")
                    print(f"  FAIL  allergen {gname} in the ingredients ({', '.join(found[gname])}) but not in 'contains'")
            for gname in sorted(declared_groups - set(found)):
                warns.append(f"{name}: {gname} declared but no word for it found in the ingredients")
                print(f"  WARN  allergen {gname} declared but not found in the ingredients; check the sub-ingredients")
            for u in unknown:
                warns.append(f"{name}: declared allergen '{u}' is not a group in {aname}")
                print(f"  WARN  declared allergen '{u}' is not a group in {aname}")
            if not found and not declared_groups:
                print(f"  ok    no allergen from {aname} found in the ingredients, none declared")

        if len(fails) == bad_before and len(nv) == nv_before:
            passed += 1

    print(f"\n{passed} of {len(labels)} label(s) passed every check")
    for w in warns:
        print(f"WARN {w}")
    print("Arithmetic against the named tables only; not regulatory advice. A qualified person signs off the label.")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s): " + "; ".join(fails[:5]) + (" ..." if len(fails) > 5 else ""))
        return 1
    if nv:
        print(f"RESULT not verified: " + "; ".join(nv[:5]) + (" ..." if len(nv) > 5 else ""))
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
