#!/usr/bin/env python3
"""Recompute scope 1, 2 and 3 emissions from activity data and the user's own emission factors. Read-only.

  emissions_calc.py activity.csv --factors factors.json
  emissions_calc.py activity.csv --factors factors.csv --totals reported-totals.csv
  emissions_calc.py activity.csv --factors factors.json --units more-units.json --report-unit kg
  emissions_calc.py activity.csv --factors factors.json --map activity="Fuel type" --out results.csv

What it does, per activity row:
  factor      looks up the row's activity (the factor key) in the factor file
  units       converts the row's quantity into the unit the factor is per (MWh -> kWh, US gallons -> L,
              miles -> km), using references/units.json plus --units; a unit of another kind (m3 against a
              per-kWh factor, USD against a per-EUR factor) cannot be converted and is a failure
  emissions   quantity x conversion x factor, in tCO2e (or kgCO2e with --report-unit kg)
  stated      if the row has a stated CO2e column, compares it with the recomputed figure
  totals      sums per scope and per scope + category; with --totals compares your reported totals
Scope must be 1, 2 or 3 ("Scope 2" and "S2" are read too). Scope 3 categories written as a number
(6, "Cat 6", "Category 6") must be 1 to 15.

Activity columns are found by common names; --map canonical=header (repeatable) names one it missed.
Canonical names: id scope category activity quantity unit site period method stated.
A stated column whose name contains "kg" is read as kgCO2e, otherwise tCO2e; --stated-unit overrides.

Factor file: JSON {"factors": {"diesel": {"value": "2.70", "unit": "kgCO2e/L", "source": "..."}}}
or CSV with columns key, value, unit (and source). Factor units are gCO2e, kgCO2e or tCO2e per a unit
in the units table. Factors are taken as CO2e; gas-by-gas factors and GWPs are not handled.
Totals file (CSV): scope, category (blank for the scope total; scope "total" for the grand total), co2e.

Not assurance and not a verification under any standard: it checks the arithmetic against the factors
you give. Whether a factor is the right one for your activity, region and year is not checked.

Exit codes: 0 = pass, 1 = fail (a factor in a unit of another kind, a stated figure or total that does not
            match, a scope or scope 3 category that does not exist, a repeated row id),
            2 = not verified (a factor missing, a unit not in the table, a quantity unreadable)
                or blocked (no activity file, no factor file, columns it cannot map, --out exists).
The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, getcontext

getcontext().prec = 34
HERE = pathlib.Path(__file__).resolve().parent
REF = HERE.parent / "references"

ALIASES = {
    "id": ["id", "row_id", "ref", "reference", "line", "record_id"],
    "scope": ["scope", "ghg_scope"],
    "category": ["category", "scope_3_category", "scope3_category", "cat", "source_category", "emission_category"],
    "activity": ["activity", "factor_key", "factor", "factor_id", "activity_type", "fuel", "emission_source"],
    "quantity": ["quantity", "qty", "amount", "activity_amount", "activity_data", "consumption", "value"],
    "unit": ["unit", "units", "uom", "activity_unit"],
    "site": ["site", "facility", "location", "entity"],
    "period": ["period", "year", "month", "reporting_period"],
    "method": ["method", "scope_2_method", "scope2_method"],
    "stated": ["stated_co2e", "co2e", "tco2e", "co2e_t", "co2e_tonnes", "kgco2e", "co2e_kg", "emissions",
               "reported_co2e", "stated_tco2e", "stated_kgco2e"],
}
MASS = {"g": Decimal("0.001"), "kg": Decimal(1), "t": Decimal(1000), "tonne": Decimal(1000), "tonnes": Decimal(1000)}
FACTOR_UNIT = re.compile(r"^\s*(g|kg|t|tonnes?)\s*(?:co2e?|co2-?eq|co₂e)?\s*(?:/|per)\s*(.+?)\s*$", re.I)


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def num(text):
    """Parse a number; None if empty, ValueError if unreadable."""
    if text is None or str(text).strip() == "":
        return None
    s = str(text).strip().replace(",", "").replace(" ", "")
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(text)


def fmt(d, places=None):
    if places is not None:
        d = d.quantize(Decimal(1).scaleb(-places))
        return f"{d:f}"
    s = f"{d.normalize():f}"
    return s


def half_unit(text):
    """Half a unit of the last decimal written in text: '12.3' -> 0.05, '12' -> 0.5."""
    s = str(text).strip()
    places = len(s.split(".", 1)[1]) if "." in s else 0
    return Decimal(5).scaleb(-(places + 1))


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


def load_units(paths):
    """Return lookup: lowered name or alias -> (canonical name, dimension, size in base)."""
    table = {}
    for path in paths:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        units = data.get("units", data) if isinstance(data, dict) else {}
        for name, entry in units.items():
            if not isinstance(entry, dict):
                continue
            size = Decimal(str(entry["value"]))
            dim = str(entry["dimension"])
            for alias in [name] + list(entry.get("aliases", [])):
                table[str(alias).strip().lower()] = (name, dim, size)
    return table


def load_factors(path):
    """Return (factors, problems). factors: normed key -> dict(key, value text, unit text, source)."""
    p = pathlib.Path(path)
    out, problems = {}, []
    if p.suffix.lower() == ".csv":
        with open(p, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            normed = {norm(h): h for h in (reader.fieldnames or [])}
            pick = lambda names: next((normed[n] for n in names if n in normed), None)
            k = pick(["key", "factor_key", "activity", "name", "id", "factor_id"])
            v = pick(["value", "factor", "ef", "emission_factor", "co2e_factor"])
            u = pick(["unit", "units", "factor_unit"])
            s = pick(["source", "reference", "dataset"])
            if not (k and v and u):
                raise ValueError(f"factor CSV needs key, value and unit columns; saw {', '.join(reader.fieldnames or [])}")
            for row in reader:
                key = (row.get(k) or "").strip()
                if key:
                    out[norm(key)] = {"key": key, "value": (row.get(v) or "").strip(), "unit": (row.get(u) or "").strip(),
                                      "source": (row.get(s) or "").strip() if s else ""}
        return out, problems
    data = json.loads(p.read_text(encoding="utf-8"))
    table = data.get("factors", data) if isinstance(data, dict) else {}
    if isinstance(table, list):
        table = {str(e.get("key", e.get("activity", ""))): e for e in table if isinstance(e, dict)}
    for key, entry in table.items():
        if not isinstance(entry, dict):
            continue
        val = entry.get("value", entry.get("factor", entry.get("co2e")))
        out[norm(key)] = {"key": key, "value": "" if val is None else str(val).strip(),
                          "unit": str(entry.get("unit", "")).strip(), "source": str(entry.get("source", "")).strip()}
    return out, problems


def parse_scope(text):
    m = re.match(r"^\s*(?:scope\s*|s)?([123])\s*$", str(text or ""), re.I)
    return m.group(1) if m else None


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("activity", help="CSV of activity data, one row per activity")
    p.add_argument("--factors", help="your emission factor file (.json or .csv)")
    p.add_argument("--units", action="append", default=[], help="extra units JSON in the format of references/units.json")
    p.add_argument("--totals", help="CSV of your reported totals to compare: scope, category, co2e")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--report-unit", choices=["t", "kg"], default="t", help="tCO2e (default) or kgCO2e")
    p.add_argument("--stated-unit", choices=["t", "kg"], help="unit of the stated CO2e column (default from its name)")
    p.add_argument("--tolerance", help="percent of the recomputed figure accepted as rounding (default in references/thresholds.json)")
    p.add_argument("--out", help="write a per-row results CSV to this NEW file (refuses to overwrite)")
    args = p.parse_args()

    src = pathlib.Path(args.activity)
    if not src.is_file():
        print(f"blocked: activity file {src} does not exist")
        return 2
    if not args.factors:
        print("blocked: no factor file; pass --factors with the emission factors you use (references/example-factors.json shows the format)")
        return 2
    if not pathlib.Path(args.factors).is_file():
        print(f"blocked: factor file {args.factors} does not exist")
        return 2
    if args.out and pathlib.Path(args.out).exists():
        print(f"blocked: --out {args.out} exists; give a new file name")
        return 2
    mapping = {}
    for m in args.map:
        k, sep, v = m.partition("=")
        if not sep or k.strip() not in ALIASES:
            print(f"blocked: --map {m!r} is not CANON=HEADER with CANON one of: {', '.join(ALIASES)}")
            return 2
        mapping[k.strip()] = v.strip()

    try:
        thresholds = json.loads((REF / "thresholds.json").read_text(encoding="utf-8"))
        rel = Decimal(str(thresholds["relative_tolerance_percent"]["value"]))
    except (OSError, ValueError, KeyError):
        rel = Decimal("0.5")
    if args.tolerance:
        try:
            rel = Decimal(args.tolerance)
        except InvalidOperation:
            print(f"blocked: --tolerance {args.tolerance!r} is not a number")
            return 2
    try:
        units = load_units([REF / "units.json"] + args.units)
    except (OSError, ValueError, KeyError, InvalidOperation) as exc:
        print(f"blocked: cannot read a units file: {exc}")
        return 2
    try:
        factors, _ = load_factors(args.factors)
    except (OSError, ValueError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read the factor file {args.factors}: {exc}")
        return 2
    if not factors:
        print(f"blocked: no factors found in {args.factors}")
        return 2
    try:
        s3 = json.loads((REF / "scope3-categories.json").read_text(encoding="utf-8"))["categories"]["value"]
    except (OSError, ValueError, KeyError):
        s3 = {str(n): f"category {n}" for n in range(1, 16)}

    try:
        with open(src, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    cols = map_headers(headers, mapping)
    need = [c for c in ("scope", "activity", "quantity", "unit") if c not in cols]
    if need:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no column for {', '.join(need)}; name it with --map {need[0]}=<header>")
        return 2
    rows = [(i, r) for i, r in enumerate(rows, 2) if any((v or "").strip() for v in r.values() if isinstance(v, str))]
    if not rows:
        print(f"blocked: no activity rows in {src}")
        return 2
    stated_unit = args.stated_unit or ("kg" if "stated" in cols and "kg" in cols["stated"].lower() else "t")
    rep = MASS[args.report_unit]
    st_mass = MASS[stated_unit]

    print(f"emissions calc: {len(rows)} activity rows from {src}, {len(factors)} factors from {args.factors}")
    print(f"reporting in {args.report_unit}CO2e; tolerance {fmt(rel)}% of the recomputed figure or half a unit of the "
          f"stated figure's last decimal; units: references/units.json" + (f" + {', '.join(args.units)}" if args.units else ""))
    fails, unverified, warns, info = [], [], [], []
    totals, incomplete, results = {}, {}, []
    ids, seen_keys, methods, unsourced = {}, {}, set(), set()

    for i, row in rows:
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else ""
        rid = get("id") or f"row {i}"
        tag = f"{rid} (row {i})" if get("id") else f"row {i}"
        if get("id"):
            ids.setdefault(rid, []).append(i)
        res = {"row": i, "id": get("id"), "scope": get("scope"), "category": get("category"), "activity": get("activity"),
               "quantity": get("quantity"), "unit": get("unit"), "factor": "", "factor_unit": "", "co2e": "", "status": ""}
        results.append(res)
        scope = parse_scope(get("scope"))
        if scope is None:
            fails.append(f"{tag}: scope {get('scope')!r} is not 1, 2 or 3")
            res["status"] = "fail: scope"
            continue
        cat = get("category") or "(no category)"
        if scope == "3":
            m = re.match(r"^\s*(?:cat(?:egory)?\.?\s*)?(\d+)\b", cat, re.I)
            if m:
                if m.group(1).lstrip("0") not in s3:
                    fails.append(f"{tag}: scope 3 category {cat!r} is not one of 1 to 15")
                    res["status"] = "fail: category"
                    continue
                n = m.group(1).lstrip("0")
                cat = f"{n} {s3[n]}"
            elif cat != "(no category)":
                warns.append(f"{tag}: scope 3 category {cat!r} is not a number 1 to 15; grouped as written")
        if scope == "2" and get("method"):
            methods.add(get("method").lower())
        group = (scope, cat)
        dup_key = (get("site"), get("period"), scope, get("activity").lower(), get("quantity"), get("unit").lower())
        seen_keys.setdefault(dup_key, []).append(tag)

        def not_done(why):
            unverified.append(f"{tag}: {why}; not in the totals")
            incomplete[group] = incomplete.get(group, 0) + 1
            incomplete[(scope, None)] = incomplete.get((scope, None), 0) + 1
            res["status"] = "not verified: " + why

        try:
            qty = num(get("quantity"))
        except ValueError:
            not_done(f"quantity {get('quantity')!r} is unreadable")
            continue
        if qty is None:
            not_done("no quantity")
            continue
        if qty < 0:
            warns.append(f"{tag}: negative quantity {fmt(qty)}; it reduces the total (a correction?)")
        key = get("activity")
        f = factors.get(norm(key)) if key else None
        if f is None:
            not_done(f"no factor for activity {key!r} in the factor file" if key else "no activity named")
            continue
        res["factor"], res["factor_unit"] = f["value"], f["unit"]
        try:
            fval = num(f["value"])
        except ValueError:
            fval = None
        if fval is None:
            not_done(f"factor {f['key']!r} has no readable value ({f['value']!r})")
            continue
        fm = FACTOR_UNIT.match(f["unit"])
        if not fm:
            not_done(f"factor {f['key']!r} unit {f['unit']!r} is not gCO2e, kgCO2e or tCO2e per a unit")
            continue
        num_mass = MASS[fm.group(1).lower()]
        per = fm.group(2).strip()
        if not f["source"]:
            unsourced.add(f["key"])
        au = units.get(get("unit").lower())
        fu = units.get(per.lower())
        if not get("unit"):
            not_done("no unit")
            continue
        if au is None:
            not_done(f"unit {get('unit')!r} is not in the units table (add it with --units)")
            continue
        if fu is None:
            not_done(f"factor {f['key']!r} is per {per!r}, which is not in the units table (add it with --units)")
            continue
        if au[1] != fu[1]:
            fails.append(f"{tag}: activity {key!r} is in {get('unit')} ({au[1]}) but its factor is {fmt(fval)} {f['unit']} "
                         f"({fu[1]}); a unit of another kind cannot be converted, so the row is not in the totals")
            incomplete[group] = incomplete.get(group, 0) + 1
            incomplete[(scope, None)] = incomplete.get((scope, None), 0) + 1
            res["status"] = "fail: unit mismatch"
            continue
        if fval < 0:
            warns.append(f"{tag}: factor {f['key']!r} is negative ({fmt(fval)})")
        converted = qty * au[2] / fu[2]
        co2e = converted * fval * num_mass / rep
        res["co2e"] = fmt(co2e, 6)
        res["status"] = "computed"
        conv = "" if au[0] == fu[0] else f" ({fmt(qty)} {get('unit')} = {fmt(converted.quantize(Decimal('0.000001')))} {fu[0]})"
        totals[group] = totals.get(group, Decimal(0)) + co2e
        totals[(scope, None)] = totals.get((scope, None), Decimal(0)) + co2e
        st_text = get("stated")
        if st_text:
            try:
                st = num(st_text)
            except ValueError:
                unverified.append(f"{tag}: stated CO2e {st_text!r} is unreadable, so it is not compared")
                continue
            recomputed_st = co2e * rep / st_mass
            tol = max(abs(recomputed_st) * rel / 100, half_unit(st_text))
            if abs(st - recomputed_st) > tol:
                fails.append(f"{tag}: stated {st_text} {stated_unit}CO2e, recomputed {fmt(recomputed_st, 3)} {stated_unit}CO2e "
                             f"from {fmt(qty)} {get('unit')} x {fmt(fval)} {f['unit']}{conv}")
                res["status"] = "fail: stated differs"
            else:
                info.append(f"{tag}: stated {st_text} matches {fmt(recomputed_st, 3)}{conv}")
        elif conv:
            info.append(f"{tag}: converted{conv}")

    for rid, where in ids.items():
        if len(where) > 1:
            fails.append(f"{rid}: row id used {len(where)} times (rows {', '.join(map(str, where))})")
    for k, tags in seen_keys.items():
        if len(tags) > 1:
            warns.append(f"{', '.join(tags)}: same site, period, activity, quantity and unit; possible double count")
    if {"location", "location-based"} & methods and {"market", "market-based"} & methods:
        warns.append("scope 2 rows carry both location- and market-based figures; the scope 2 total here adds them, "
                     "which counts the same electricity twice. Report the two methods separately")
    for k in sorted(unsourced):
        warns.append(f"factor {k!r} has no source in the factor file; a reader cannot trace it")

    # --- totals ---
    u = args.report_unit
    print("totals (recomputed):")
    grand, grand_incomplete = Decimal(0), 0
    for scope in ("1", "2", "3"):
        if (scope, None) not in totals and (scope, None) not in incomplete:
            continue
        t = totals.get((scope, None), Decimal(0))
        grand += t
        gap = incomplete.get((scope, None), 0)
        grand_incomplete += gap
        print(f"  scope {scope}: {fmt(t, 3)} {u}CO2e" + (f"  (incomplete: {gap} row(s) not computed)" if gap else ""))
        cats = sorted({k[1] for k in list(totals) + list(incomplete) if k[0] == scope and k[1] is not None})
        for c in cats:
            g = incomplete.get((scope, c), 0)
            print(f"    {c}: {fmt(totals.get((scope, c), Decimal(0)), 3)} {u}CO2e" + (f"  (incomplete: {g})" if g else ""))
    print(f"  all scopes: {fmt(grand, 3)} {u}CO2e" + (f"  (incomplete: {grand_incomplete} row(s) not computed)" if grand_incomplete else ""))

    if args.totals:
        try:
            with open(args.totals, newline="", encoding="utf-8-sig") as fh:
                treader = csv.DictReader(fh)
                tcols = map_headers(treader.fieldnames or [], {})
                trows = list(treader)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read the totals file {args.totals}: {exc}")
            return 2
        if "scope" not in tcols or "stated" not in tcols:
            print(f"columns seen in totals: {', '.join(treader.fieldnames or [])}")
            print("blocked: the totals file needs a scope column and a co2e column")
            return 2
        tmass = MASS[args.stated_unit or ("kg" if "kg" in tcols["stated"].lower() else "t")]
        tu = "kg" if tmass == MASS["kg"] else "t"
        for i, row in enumerate(trows, 2):
            sc_text = (row.get(tcols["scope"]) or "").strip()
            cat_text = (row.get(tcols["category"]) or "").strip() if "category" in tcols else ""
            val_text = (row.get(tcols["stated"]) or "").strip()
            if not sc_text and not val_text:
                continue
            label = f"reported {sc_text}" + (f" / {cat_text}" if cat_text else "")
            try:
                val = num(val_text)
            except ValueError:
                val = None
            if val is None:
                unverified.append(f"{label} (totals row {i}): value {val_text!r} is unreadable")
                continue
            if sc_text.lower() in ("total", "all", "all scopes", "grand total"):
                rec, gap = grand, grand_incomplete
            else:
                sc = parse_scope(sc_text)
                if sc is None:
                    fails.append(f"{label} (totals row {i}): scope {sc_text!r} is not 1, 2, 3 or total")
                    continue
                c = None
                if cat_text:
                    m = re.match(r"^\s*(?:cat(?:egory)?\.?\s*)?(\d+)\b", cat_text, re.I)
                    c = f"{m.group(1).lstrip('0')} {s3.get(m.group(1).lstrip('0'), '')}" if sc == "3" and m else cat_text
                rec, gap = totals.get((sc, c), Decimal(0)), incomplete.get((sc, c), 0)
                if c is not None and (sc, c) not in totals and (sc, c) not in incomplete:
                    fails.append(f"{label} (totals row {i}): no activity rows in that scope and category")
                    continue
            rec_st = rec * rep / tmass
            if gap:
                unverified.append(f"{label}: not compared, {gap} row(s) in it were not computed (recomputed so far {fmt(rec_st, 3)})")
                continue
            tol = max(abs(rec_st) * rel / 100, half_unit(val_text))
            if abs(val - rec_st) > tol:
                fails.append(f"{label} (totals row {i}): reported {val_text} {tu}CO2e, recomputed {fmt(rec_st, 3)} {tu}CO2e")
            else:
                info.append(f"{label}: reported {val_text} matches {fmt(rec_st, 3)} {tu}CO2e")

    computed = sum(1 for r in results if r["status"] == "computed" or r["status"] == "fail: stated differs")
    print(f"rows computed: {computed} of {len(rows)}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    if args.out:
        try:
            with open(args.out, "x", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(results[0].keys()))
                w.writeheader()
                w.writerows(results)
            print(f"per-row results written to {args.out}")
        except FileExistsError:
            print(f"blocked: --out {args.out} appeared during the run; not overwritten")
            return 2
    print("note: arithmetic against your factor file only; unit sizes in references/units.json are unverified; "
          "not assurance, and whether a factor fits the activity, region and year is not checked")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be computed or compared; the totals are incomplete")
        return 2
    had_stated = "stated" in cols and any((r.get(cols["stated"]) or "").strip() for _, r in rows)
    print(f"RESULT pass: {len(rows)} rows recomputed, totals complete for scope "
          f"{', '.join(s for s in ('1', '2', '3') if (s, None) in totals)}"
          + ("" if had_stated or args.totals else "; no stated figures to compare"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
