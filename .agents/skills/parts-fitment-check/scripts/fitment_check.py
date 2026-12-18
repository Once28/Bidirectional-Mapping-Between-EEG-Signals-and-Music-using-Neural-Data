#!/usr/bin/env python3
"""Check a parts fitment table (part, make, model, year range, engine) for overlaps, gaps, unknown vehicles
and conflicting variants. Read-only: it never changes the files it reads and writes no files.

  fitment_check.py fitment.csv --vehicles vehicles.csv
  fitment_check.py fitment.csv --skip-vehicles                  check the table alone
  fitment_check.py fitment.csv --vehicles v.csv --map part="Part #" --map years="Yrs"
  fitment_check.py fitment.csv --vehicles v.csv --rules my-rules.json --allow-gaps

What it checks:
  rows        each row has a part, make, model and a readable year range; the range is not reversed
              and lies between year_min and the current year + years_ahead (references/fitment-rules.json)
  overlaps    rows for the same part and the same vehicle (make, model, engine, other variant columns,
              position) whose year ranges overlap, including exact duplicate rows
  gaps        years missing between two ranges for the same part and vehicle (2010-2012 and 2014-2016
              leaves 2013 out). With --vehicles, a gap year the vehicle list does not have (the vehicle was
              not built that year) is not a gap. --allow-gaps turns gaps into warnings
  unknown     with --vehicles: every make, model, engine and year a row names is in the vehicle list;
              a close spelling in the list is suggested. Vehicles in the list with no fitment rows are
              listed for information only
  conflicts   the same part and vehicle listed both for every variant (engine blank or "all") and for one
              variant (engine 2.0L) in overlapping years; and the same part listed with values the rules
              file calls exclusive (position left and right) for the same vehicle and years

Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: part make model year_from year_to years engine trim drive body transmission position.
Years are given as year_from and year_to, or one years column ("2014-2017", "2014 to 2017", "2016").
An open range ("2019-", "2019-present") is not verified unless --open-end YEAR closes it.
The vehicle list is a CSV with make, model, a year (or a year range) and, if it has one, an engine.
Row numbers are line numbers in the file; the header is line 1.

The rules in references/fitment-rules.json are mstack defaults and examples, not an industry standard.

Exit codes: 0 = pass, 1 = fail (overlap, duplicate, gap, unknown vehicle, conflict, impossible or missing value),
            2 = not verified (a year range it could not read, no vehicle list and no --skip-vehicles)
                or blocked (no file, no rows, columns it cannot map, an unreadable rules or vehicle file).
The last line printed is the result.
"""
import argparse
import csv
import datetime
import difflib
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "fitment-rules.json"

ALIASES = {
    "part": ["part", "part_number", "part_no", "partnumber", "part_num", "sku", "pn", "item", "item_number"],
    "make": ["make", "vehicle_make", "car_make", "marque"],
    "model": ["model", "vehicle_model", "car_model"],
    "year_from": ["year_from", "from_year", "start_year", "year_start", "begin_year", "first_year", "yr_from"],
    "year_to": ["year_to", "to_year", "end_year", "year_end", "last_year", "yr_to"],
    "years": ["years", "year_range", "year", "model_year", "model_years", "yrs"],
    "engine": ["engine", "engine_size", "engine_code", "displacement", "motor"],
    "trim": ["trim", "submodel", "sub_model", "series"],
    "drive": ["drive", "drivetrain", "drive_type"],
    "body": ["body", "body_style", "body_type"],
    "transmission": ["transmission", "trans", "gearbox"],
    "position": ["position", "side", "location", "fitment_position"],
}
VARIANTS = ["engine", "trim", "drive", "body", "transmission"]
OPEN = re.compile(r"^(\d{4})\s*(?:[-–—]|to|\+)\s*(?:present|now|on|onward|onwards|current|)$", re.I)
RANGE = re.compile(r"^(\d{4})\s*(?:[-–—/]|to)\s*(\d{4})$", re.I)


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def key_text(value):
    """Value used for matching: case and spacing ignored."""
    return re.sub(r"\s+", "", str(value or "")).casefold()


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


class OpenEnded(ValueError):
    pass


def parse_range(start, end, single):
    """Return (lo, hi) from start/end columns or a single years column. Raise ValueError or OpenEnded."""
    if start or end:
        if start and not end:
            if OPEN.match(start.strip()):
                raise OpenEnded(start)
            single = start
        elif end and not start:
            raise ValueError(f"year_to {end!r} without year_from")
        else:
            if not re.fullmatch(r"\d{4}", start.strip()):
                raise ValueError(start)
            if re.fullmatch(r"(present|now|current|)", end.strip(), re.I):
                raise OpenEnded(f"{start}-{end}")
            if not re.fullmatch(r"\d{4}", end.strip()):
                raise ValueError(end)
            return int(start), int(end)
    s = (single or "").strip()
    if not s:
        raise ValueError("no year")
    if re.fullmatch(r"\d{4}", s):
        return int(s), int(s)
    m = RANGE.match(s)
    if m:
        return int(m.group(1)), int(m.group(2))
    if OPEN.match(s):
        raise OpenEnded(s)
    raise ValueError(s)


def read_table(path, mapping):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    return headers, rows, map_headers(headers, mapping)


def span(lo, hi):
    return str(lo) if lo == hi else f"{lo}-{hi}"


def spans(years):
    """[2013, 2014, 2016] -> '2013-2014, 2016'"""
    out, years = [], sorted(years)
    for y in years:
        if out and y == out[-1][1] + 1:
            out[-1][1] = y
        else:
            out.append([y, y])
    return ", ".join(span(a, b) for a, b in out)


def load_rules(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    val = lambda k, d: data.get(k, {}).get("value", d) if isinstance(data.get(k), dict) else data.get(k, d)
    return {"year_min": int(val("year_min", 1900)), "years_ahead": int(val("years_ahead", 2)),
            "wildcards": {key_text(w) for w in val("wildcards", ["", "all", "any", "*"])},
            "exclusive": val("exclusive", {}) or {}}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("fitment", help="CSV fitment table, one row per part and vehicle year range")
    p.add_argument("--vehicles", help="CSV vehicle list (make, model, year or year range, engine)")
    p.add_argument("--skip-vehicles", action="store_true", help="no vehicle list: unknown vehicles are not checked, and the run can still pass")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a fitment column (repeatable)")
    p.add_argument("--vmap", action="append", default=[], metavar="CANON=HEADER", help="name a vehicle-list column (repeatable)")
    p.add_argument("--rules", help=f"rules JSON (default {RULES_FILE.name} in references/)")
    p.add_argument("--allow-gaps", action="store_true", help="report gaps as warnings, not failures")
    p.add_argument("--open-end", type=int, metavar="YEAR", help="last year for open ranges such as 2019-present")
    args = p.parse_args()

    src = pathlib.Path(args.fitment)
    if not src.is_file():
        print(f"blocked: {src} does not exist or is not a file")
        return 2
    maps = {}
    for flag, items in (("--map", args.map), ("--vmap", args.vmap)):
        maps[flag] = {}
        for m in items:
            k, sep, v = m.partition("=")
            if not sep or k.strip() not in ALIASES:
                print(f"blocked: {flag} {m!r} is not CANON=HEADER with CANON one of: {', '.join(ALIASES)}")
                return 2
            maps[flag][k.strip()] = v.strip()
    try:
        rules = load_rules(args.rules or RULES_FILE)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        print(f"blocked: cannot read the rules file {args.rules or RULES_FILE}: {exc}")
        return 2
    try:
        headers, raw, cols = read_table(src, maps["--map"])
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    lacking = [c for c in ("part", "make", "model") if c not in cols]
    if not ({"year_from", "years"} & set(cols)):
        lacking.append("years (or year_from)")
    if lacking:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no column for {', '.join(lacking)}; name it with --map, for example --map part=<header>")
        return 2
    if not raw:
        print(f"blocked: no rows in {src}")
        return 2

    this_year = datetime.date.today().year
    ymin, ymax = rules["year_min"], this_year + rules["years_ahead"]
    wild = rules["wildcards"]
    variants = [c for c in VARIANTS if c in cols]
    print(f"fitment check: {len(raw)} rows from {src}")
    print(f"columns used: {', '.join(f'{k}={v}' for k, v in cols.items())}")
    if "engine" not in cols:
        print("note: no engine column, so every row is read as fitting all engines")
    print(f"plausible years: {ymin} to {ymax}; rules: {args.rules or 'references/' + RULES_FILE.name} (mstack defaults, unverified)")
    fails, unverified, warns, info = [], [], [], []
    flagged = set()

    rows = []
    for i, r in enumerate(raw, 2):
        get = lambda c: (r.get(cols[c]) or "").strip() if c in cols else ""
        part, make, model = get("part"), get("make"), get("model")
        missing = [n for n, v in (("part", part), ("make", make), ("model", model)) if not v]
        if missing:
            fails.append(f"row {i}: missing {', '.join(missing)}")
            flagged.add(i)
            continue
        try:
            lo, hi = parse_range(get("year_from"), get("year_to"), get("years"))
        except OpenEnded as exc:
            if args.open_end is None:
                unverified.append(f"row {i} ({part} {make} {model}): open year range {exc}; give --open-end YEAR")
                flagged.add(i)
                continue
            lo, hi = int(str(exc)[:4]), args.open_end
        except ValueError as exc:
            unverified.append(f"row {i} ({part} {make} {model}): unreadable year {exc}")
            flagged.add(i)
            continue
        if lo > hi:
            fails.append(f"row {i} ({part} {make} {model}): year range {lo}-{hi} runs backwards")
            flagged.add(i)
            continue
        if lo < ymin or hi > ymax:
            fails.append(f"row {i} ({part} {make} {model}): year range {span(lo, hi)} is outside {ymin}-{ymax}")
            flagged.add(i)
            continue
        var = {c: (None if key_text(get(c)) in wild else key_text(get(c))) for c in variants}
        shown = {c: get(c) for c in variants}
        pos = get("position")
        rows.append({"row": i, "part": part, "make": make, "model": model, "lo": lo, "hi": hi, "var": var,
                     "shown": shown, "pos": None if key_text(pos) in wild else key_text(pos), "pos_shown": pos,
                     "pk": key_text(part), "vk": (key_text(make), key_text(model))})

    def label(r, with_pos=True):
        bits = [r["make"], r["model"]] + [r["shown"][c] or f"all {c}s" for c in variants]
        if with_pos and r["pos_shown"]:
            bits.append(r["pos_shown"])
        return " ".join(bits)

    # --- vehicle list ---
    vehicles, vyears, veng = None, {}, False
    if args.vehicles:
        vpath = pathlib.Path(args.vehicles)
        if not vpath.is_file():
            print(f"blocked: vehicle list {vpath} does not exist")
            return 2
        try:
            vhead, vraw, vcols = read_table(vpath, maps["--vmap"])
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read the vehicle list {vpath}: {exc}")
            return 2
        if not {"make", "model"} <= set(vcols) or not ({"year_from", "years"} & set(vcols)) or not vraw:
            print(f"vehicle list columns seen: {', '.join(vhead) or '(none)'}")
            print("blocked: the vehicle list needs rows with make, model and a year; name columns with --vmap")
            return 2
        veng = "engine" in vcols
        vehicles = set()
        for j, r in enumerate(vraw, 2):
            get = lambda c: (r.get(vcols[c]) or "").strip() if c in vcols else ""
            try:
                lo, hi = parse_range(get("year_from"), get("year_to"), get("years"))
            except ValueError as exc:
                unverified.append(f"vehicle list row {j}: unreadable year {exc}")
                continue
            mk = (key_text(get("make")), key_text(get("model")))
            vyears.setdefault(mk, {"name": f"{get('make')} {get('model')}", "years": set()})
            for y in range(lo, hi + 1):
                vehicles.add(mk + ((key_text(get("engine")) or None) if veng else None, y))
                vyears[mk]["years"].add(y)
        print(f"vehicle list: {len(vraw)} rows from {vpath}" + ("" if veng else "; no engine column, engines not matched"))

    def in_list(r, y):
        if (r["vk"] + (None, y)) in vehicles:
            return True
        if not veng:
            return False
        eng = r["var"].get("engine")
        if eng is None:
            return any(v[:2] == r["vk"] and v[3] == y for v in vehicles)
        return (r["vk"] + (eng, y)) in vehicles

    # --- overlaps, duplicates and gaps per part and vehicle ---
    groups = {}
    for r in rows:
        k = (r["pk"], r["vk"], tuple(r["var"].get(c) for c in variants), r["pos"])
        groups.setdefault(k, []).append(r)
    for k, items in groups.items():
        items.sort(key=lambda r: (r["lo"], r["hi"]))
        name = f"{items[0]['part']} on {label(items[0])}"
        reach = items[0]
        for r in items[1:]:
            if r["lo"] == reach["lo"] and r["hi"] == reach["hi"]:
                fails.append(f"{name}: rows {reach['row']} and {r['row']} are duplicates ({span(r['lo'], r['hi'])})")
                flagged.update({reach["row"], r["row"]})
            elif r["lo"] <= reach["hi"]:
                fails.append(f"{name}: rows {reach['row']} ({span(reach['lo'], reach['hi'])}) and {r['row']} "
                             f"({span(r['lo'], r['hi'])}) overlap in {span(r['lo'], min(r['hi'], reach['hi']))}")
                flagged.update({reach["row"], r["row"]})
            else:
                gap = list(range(reach["hi"] + 1, r["lo"]))
                where = f"between rows {reach['row']} and {r['row']}"
                if gap and vehicles is not None:
                    built = [y for y in gap if in_list(r, y)]
                    if not built:
                        info.append(f"{name}: {spans(gap)} not in the vehicle list, so no gap {where}")
                        gap = []
                    else:
                        gap = built
                if gap:
                    text = f"{name}: gap {where}, {spans(gap)} not covered"
                    if args.allow_gaps:
                        warns.append(text)
                    else:
                        fails.append(text)
                        flagged.update({reach["row"], r["row"]})
                elif r["lo"] == reach["hi"] + 1:
                    info.append(f"{name}: rows {reach['row']} and {r['row']} run on from each other and could be one row")
            if r["hi"] >= reach["hi"]:
                reach = r

    # --- conflicting variants ---
    by_vehicle = {}
    for r in rows:
        by_vehicle.setdefault((r["pk"], r["vk"]), []).append(r)
    excl = {c: [{key_text(v) for v in grp} for grp in g] for c, g in rules["exclusive"].items() if c in cols}
    for items in by_vehicle.values():
        for a_i, a in enumerate(items):
            for b in items[a_i + 1:]:
                if a["hi"] < b["lo"] or b["hi"] < a["lo"]:
                    continue
                both = span(max(a["lo"], b["lo"]), min(a["hi"], b["hi"]))
                fields = {c: (a["var"][c], b["var"][c]) for c in variants}
                fields["position"] = (a["pos"], b["pos"])
                clash = [c for c, (x, y) in fields.items() if x and y and x != y]
                ex = [c for c in clash if c in excl and any({fields[c][0], fields[c][1]} <= g for g in excl[c])]
                if clash and set(clash) == set(ex):
                    c = ex[0]
                    fails.append(f"{a['part']} on {a['make']} {a['model']} {both}: rows {a['row']} and {b['row']} list it as "
                                 f"both {c} {fields[c][0]} and {fields[c][1]}, which the rules call exclusive")
                    flagged.update({a["row"], b["row"]})
                    continue
                if clash:
                    continue
                loose = [c for c in variants if (fields[c][0] is None) != (fields[c][1] is None)]
                if loose and a["pos"] == b["pos"]:
                    c = loose[0]
                    wide, narrow = (a, b) if a["var"][c] is None else (b, a)
                    fails.append(f"{a['part']} on {a['make']} {a['model']} {both}: row {wide['row']} fits all {c}s but row "
                                 f"{narrow['row']} fits only {c} {narrow['shown'][c]}; one of them is wrong")
                    flagged.update({a["row"], b["row"]})

    # --- unknown vehicles ---
    if vehicles is not None:
        names = {mk: v["name"] for mk, v in vyears.items()}
        used = set()
        for r in rows:
            gone = [y for y in range(r["lo"], r["hi"] + 1) if not in_list(r, y)]
            used.add(r["vk"])
            if not gone:
                continue
            hint = ""
            if r["vk"] not in vyears:
                close = difflib.get_close_matches(" ".join(r["vk"]), [" ".join(k) for k in names], n=1, cutoff=0.75)
                if close:
                    hint = f"; did you mean {names[tuple(close[0].split(' ', 1))]}?"
            fails.append(f"row {r['row']} ({r['part']}): {label(r, False)} {spans(gone)} is not in the vehicle list{hint}")
            flagged.add(r["row"])
        idle = sorted(v["name"] for mk, v in vyears.items() if mk not in used)
        if idle:
            info.append(f"{len(idle)} vehicle(s) in the list have no fitment rows: {', '.join(idle[:10])}"
                        + (" ..." if len(idle) > 10 else ""))
    elif args.skip_vehicles:
        info.append("unknown vehicles not checked: --skip-vehicles was given")
    else:
        unverified.append("unknown vehicles not checked: no --vehicles list (give one, or --skip-vehicles to accept this)")

    clean = len([r for r in rows if r["row"] not in flagged])
    print(f"parts: {len({r['pk'] for r in rows})}; rows checked and fine: {clean} of {len(raw)}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked")
        return 2
    print(f"RESULT pass: {len(raw)} rows, no overlaps, gaps, unknown vehicles or conflicts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
