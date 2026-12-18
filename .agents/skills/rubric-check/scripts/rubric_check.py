#!/usr/bin/env python3
"""Check a marking rubric's structure and arithmetic: level order, points, descriptions, weights and total. Read-only.

  rubric_check.py rubric.csv                    one row per criterion and level
  rubric_check.py rubric.json                   {"max_points": 20, "criteria": [{"name", "weight", "levels": [...]}]}
  rubric_check.py rubrics/                      every .csv and .json in a folder, each one rubric
  rubric_check.py rubric.csv --max 20           the stated maximum when the file does not give one
  rubric_check.py rubric.csv --map criterion="Row" --map points="Marks"

What it checks, per rubric:
  levels       each criterion has at least min_levels levels, with no repeated level name
  order        points rise with the level: by an order/rank column when there is one, otherwise in the order the
               levels are listed (lowest first or best first, but one way only); no two levels give the same points;
               level names shared between criteria (Beginning, Proficient...) rank the same way in each criterion
  points       every level has points, none negative; a range such as "3-4" does not overlap the next level
  descriptions every level has a description, and no two levels of a criterion share the same description
  weights      if any criterion has a weight, every criterion has one and they add up to 100 percent
               (fractions adding up to 1 are accepted); no weights at all means the criteria count by their points
  total        the sum of each criterion's highest points equals the stated maximum (max_points in the file, a
               max column, or --max). A weighted rubric scored as a percentage may state 100 instead
Warnings (taste, not failure): more than max_levels_warn levels, very short descriptions, a criterion whose share
of the points differs from its weight. Limits come from references/rubric-limits.json.

It checks the rubric's own structure and sums. It does not judge whether the criteria are fair, valid or aligned
with the learning outcomes; a teacher or assessment lead decides that.

CSV columns are found by common names; --map canonical=header (repeatable) names one the script missed.
Canonical names: criterion weight level order points description max.

Exit codes: 0 = pass, 1 = fail (a rule above broken),
            2 = not verified (unreadable points or weight, no stated maximum to compare the total with)
                or blocked (no rubric found, unreadable file, columns it cannot map).
The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
LIMITS_FILE = HERE.parent / "references" / "rubric-limits.json"

ALIASES = {
    "criterion": ["criterion", "criteria", "criterion_name", "dimension", "trait", "category", "skill", "row"],
    "weight": ["weight", "weight_percent", "weight_pct", "weighting", "percent", "criterion_weight"],
    "level": ["level", "level_name", "performance_level", "band", "rating", "label"],
    "order": ["order", "rank", "level_order", "level_rank", "position", "level_number"],
    "points": ["points", "score", "pts", "marks", "mark", "value"],
    "description": ["description", "descriptor", "desc", "level_description", "performance_description", "text"],
    "max": ["max_points", "total_points", "max_total", "out_of", "maximum", "max_score", "max"],
}
JSON_KEYS = {
    "criteria": ["criteria", "rows", "dimensions", "items"],
    "criterion": ["name", "criterion", "title", "label"],
    "levels": ["levels", "scale", "ratings", "bands"],
    "level": ["name", "level", "label", "title"],
}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def text_key(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def number(text):
    """Decimal, or None if empty; ValueError if unreadable."""
    if text is None:
        return None
    s = str(text).strip().rstrip("%").strip()
    if s == "":
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(text)


def points_range(text):
    """(low, high) from "4", "3-4" or "3 to 4"; None if empty; ValueError if unreadable."""
    if text is None or str(text).strip() == "":
        return None
    s = str(text).strip()
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(-?\d+(?:\.\d+)?)", s)
    if m:
        lo, hi = Decimal(m.group(1)), Decimal(m.group(2))
        return (lo, hi) if lo <= hi else (hi, lo)
    v = number(s)
    return (v, v)


def show(rng):
    lo, hi = rng
    return f"{lo}" if lo == hi else f"{lo}-{hi}"


def load_limits():
    data = json.loads(LIMITS_FILE.read_text(encoding="utf-8"))
    return {k: v["value"] for k, v in data.items() if isinstance(v, dict) and "value" in v}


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


class Rubric:
    def __init__(self, name):
        self.name, self.title, self.criteria, self.stated_max, self.notes = name, "", [], None, []


def read_csv(path, mapping):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = map_headers(headers, mapping)
    missing = [c for c in ("criterion", "points") if c not in cols]
    if missing:
        return None, headers, missing
    rub, by_name = Rubric(path.name), {}
    maxes = set()
    for i, row in enumerate(rows, 2):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else None
        crit = get("criterion")
        if not crit:
            if any((v or "").strip() for v in row.values()):
                rub.notes.append(("fail", f"row {i}: no criterion name"))
            continue
        if get("max"):
            maxes.add(get("max"))
        c = by_name.get(crit)
        if c is None:
            c = {"name": crit, "weight": get("weight"), "levels": [], "where": f"row {i}"}
            by_name[crit] = c
            rub.criteria.append(c)
        elif get("weight") and c["weight"] and get("weight") != c["weight"]:
            rub.notes.append(("fail", f"{crit}: rows disagree on the weight ({c['weight']} vs {get('weight')} at row {i})"))
        elif get("weight") and not c["weight"]:
            c["weight"] = get("weight")
        c["levels"].append({"name": get("level") or "", "order": get("order"), "points": get("points"),
                            "description": get("description"), "where": f"row {i}"})
    if "description" not in cols:
        rub.notes.append(("fail", "no description column: no level has a description"))
    if len(maxes) > 1:
        rub.notes.append(("fail", f"rows state different maximums: {', '.join(sorted(maxes))}"))
    elif maxes:
        rub.stated_max = maxes.pop()
    return rub, headers, []


def pick(d, keys):
    for k in keys:
        for actual in d:
            if norm(actual) == k:
                return d[actual]
    return None


def read_json(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    rub = Rubric(path.name)
    if isinstance(data, list):
        crits = data
    elif isinstance(data, dict):
        crits = pick(data, JSON_KEYS["criteria"]) or []
        m = pick(data, ALIASES["max"])
        rub.stated_max = None if m is None else str(m)
        title = pick(data, ["title", "name"])
        if title:
            rub.title = str(title)
    else:
        crits = []
    for n, c in enumerate(crits, 1):
        if not isinstance(c, dict):
            rub.notes.append(("fail", f"criterion {n} is not an object"))
            continue
        name = pick(c, JSON_KEYS["criterion"])
        w = pick(c, ALIASES["weight"])
        crit = {"name": str(name).strip() if name else "", "weight": None if w is None else str(w),
                "levels": [], "where": f"criterion {n}"}
        if not crit["name"]:
            rub.notes.append(("fail", f"criterion {n} has no name"))
            crit["name"] = f"criterion {n}"
        levels = pick(c, JSON_KEYS["levels"]) or []
        if isinstance(levels, dict):
            levels = [dict(v, name=k) if isinstance(v, dict) else {"name": k, "points": v} for k, v in levels.items()]
        for k, lv in enumerate(levels, 1):
            if not isinstance(lv, dict):
                rub.notes.append(("fail", f"{crit['name']}: level {k} is not an object"))
                continue
            get = lambda keys: (lambda v: None if v is None else str(v).strip())(pick(lv, keys))
            crit["levels"].append({"name": get(JSON_KEYS["level"]) or "", "order": get(ALIASES["order"]),
                                   "points": get(ALIASES["points"]), "description": get(ALIASES["description"]),
                                   "where": f"level {k}"})
        rub.criteria.append(crit)
    return rub


def check(rub, limits, args, out):
    fails, nv, warns, info = out["fail"], out["nv"], out["warn"], out["info"]
    tag = rub.name
    before = len(fails) + len(nv)
    for kind, msg in rub.notes:
        (fails if kind == "fail" else nv).append(f"{tag}: {msg}")
    if not rub.criteria:
        fails.append(f"{tag}: no criteria")
        return False
    names = [c["name"] for c in rub.criteria]
    for n in sorted({x for x in names if names.count(x) > 1}):
        fails.append(f"{tag}: criterion '{n}' appears twice")

    top_points, rankings = {}, {}
    for c in rub.criteria:
        ct = f"{tag} / {c['name']}"
        levels = c["levels"]
        if len(levels) < int(limits["min_levels"]):
            fails.append(f"{ct}: {len(levels)} level(s); a criterion needs at least {limits['min_levels']}")
        if len(levels) > int(limits["max_levels_warn"]):
            warns.append(f"{ct}: {len(levels)} levels; more than {limits['max_levels_warn']} are hard to tell apart")
        lnames = [lv["name"] for lv in levels if lv["name"]]
        for n in sorted({x for x in lnames if lnames.count(x) > 1}):
            fails.append(f"{ct}: level name '{n}' is used twice")
        for k, lv in enumerate(levels, 1):
            if not lv["name"]:
                lv["name"] = f"level {k}"
        # points
        readable = True
        for lv in levels:
            try:
                lv["range"] = points_range(lv["points"])
            except ValueError:
                nv.append(f"{ct}: level '{lv['name']}' has unreadable points {lv['points']!r}")
                lv["range"], readable = None, False
                continue
            if lv["range"] is None:
                fails.append(f"{ct}: level '{lv['name']}' has no points")
                readable = False
            elif lv["range"][0] < 0:
                fails.append(f"{ct}: level '{lv['name']}' has negative points ({show(lv['range'])})")
        # order
        ordered_ok = False
        if readable and len(levels) >= 2:
            has_order = [lv["order"] not in (None, "") for lv in levels]
            seq, direction = levels, None
            if all(has_order):
                try:
                    seq = sorted(levels, key=lambda lv: number(lv["order"]))
                except ValueError:
                    nv.append(f"{ct}: an order value is not a number, so the level order is not checked")
                    seq = None
            elif any(has_order):
                fails.append(f"{ct}: some levels have an order value and some do not")
                seq = None
            if seq is not None:
                if direction is None:
                    direction = "up" if seq[0]["range"][0] <= seq[-1]["range"][0] else "down"
                ordered_ok = True
                for a, b in zip(seq, seq[1:]):
                    lo, hi = (a, b) if direction == "up" else (b, a)
                    if lo["range"] == hi["range"] or (lo["range"][0] == hi["range"][0]):
                        fails.append(f"{ct}: levels '{a['name']}' and '{b['name']}' give the same points ({show(a['range'])})")
                        ordered_ok = False
                    elif lo["range"][1] >= hi["range"][0]:
                        how = "listed after" if direction == "up" else "listed before"
                        if lo["range"][0] > hi["range"][0]:
                            fails.append(f"{ct}: level '{hi['name']}' ({show(hi['range'])}) is {how} "
                                         f"'{lo['name']}' ({show(lo['range'])}) but gives fewer points; points do not rise with the level")
                        else:
                            fails.append(f"{ct}: ranges of '{lo['name']}' ({show(lo['range'])}) and '{hi['name']}' "
                                         f"({show(hi['range'])}) overlap")
                        ordered_ok = False
                if ordered_ok:
                    up = seq if direction == "up" else list(reversed(seq))
                    rankings[c["name"]] = [text_key(lv["name"]) for lv in up]
        if readable and levels:
            top_points[c["name"]] = max(lv["range"][1] for lv in levels)
        # descriptions
        seen = {}
        for lv in levels:
            d = (lv["description"] or "").strip()
            if not d:
                fails.append(f"{ct}: level '{lv['name']}' has no description")
                continue
            key = text_key(d)
            if key in seen:
                fails.append(f"{ct}: levels '{seen[key]}' and '{lv['name']}' have the same description")
            else:
                seen[key] = lv["name"]
            if len(d.split()) < int(limits["min_description_words"]):
                warns.append(f"{ct}: level '{lv['name']}' description {d!r} is under {limits['min_description_words']} words")

    # shared level names rank the same way in every criterion
    pairs = {}
    for cname, order in rankings.items():
        pos = {n: i for i, n in enumerate(order)}
        for a in pos:
            for b in pos:
                if a < b:
                    pairs.setdefault((a, b), {True: [], False: []})[pos[a] < pos[b]].append(cname)
    flagged = set()
    for (a, b), votes in sorted(pairs.items()):
        if votes[True] and votes[False]:
            few, many = (votes[True], votes[False]) if len(votes[True]) < len(votes[False]) else (votes[False], votes[True])
            if len(few) == len(many):
                warns.append(f"{tag}: levels '{a}' and '{b}' rank one way in {', '.join(votes[True])} and the other way in "
                             f"{', '.join(votes[False])}")
                continue
            for cname in few:
                if cname not in flagged:
                    flagged.add(cname)
                    fails.append(f"{tag} / {cname}: level names rank differently from the other criteria "
                                 f"('{a}' and '{b}' are the other way round), so points do not rise with the level")

    # weights
    weights, weight_bad = {}, False
    given = [c for c in rub.criteria if c["weight"] not in (None, "")]
    if given:
        for c in rub.criteria:
            if c["weight"] in (None, ""):
                fails.append(f"{tag} / {c['name']}: no weight, while other criteria have one")
                weight_bad = True
                continue
            try:
                weights[c["name"]] = number(c["weight"])
            except ValueError:
                nv.append(f"{tag} / {c['name']}: unreadable weight {c['weight']!r}")
                weight_bad = True
        for n, w in weights.items():
            if w is not None and w < 0:
                fails.append(f"{tag} / {n}: negative weight {w}")
        if not weight_bad and weights:
            total = sum(weights.values())
            target, tol = Decimal(str(limits["weight_total"])), Decimal(str(limits["weight_tolerance"]))
            if all(w <= 1 for w in weights.values()) and abs(total - 1) <= tol / 100:
                info.append(f"{tag}: weights read as fractions adding up to {total} (= 100 percent)")
                weights = {k: v * 100 for k, v in weights.items()}
            elif all(w <= 1 for w in weights.values()) and total <= 1:
                parts = " + ".join(f"{k} {v}" for k, v in weights.items())
                fails.append(f"{tag}: weights read as fractions add up to {total}, not 1 (= 100 percent) ({parts})")
                weight_bad = True
            elif abs(total - target) > tol:
                parts = " + ".join(f"{k} {v}" for k, v in weights.items())
                fails.append(f"{tag}: weights add up to {total} percent, not {target} ({parts})")
                weight_bad = True
            else:
                print(f"  ok   {tag}: weights add up to {total} percent")
    else:
        info.append(f"{tag}: no weights; each criterion counts by its points")
        if args.require_weights:
            fails.append(f"{tag}: no criterion weights, and --require-weights was given")

    # total
    stated = args.max if args.max is not None else rub.stated_max
    if args.max is not None and rub.stated_max not in (None, "") and str(rub.stated_max) != str(args.max):
        warns.append(f"{tag}: the file states a maximum of {rub.stated_max}; --max {args.max} was used instead")
    if len(top_points) == len(rub.criteria):
        total = sum(top_points.values())
        print(f"  info {tag}: highest points per criterion add up to {total}")
        smax = None
        if stated in (None, ""):
            nv.append(f"{tag}: no stated maximum to compare the total {total} with; give --max or max_points")
        else:
            try:
                smax = number(stated)
            except ValueError:
                nv.append(f"{tag}: unreadable stated maximum {stated!r}")
            if smax is not None:
                if total == smax:
                    print(f"  ok   {tag}: total {total} matches the stated maximum {smax}")
                elif weights and not weight_bad and smax == Decimal(str(limits["weight_total"])):
                    info.append(f"{tag}: stated maximum {smax} read as a weighted percentage "
                                f"(score = sum of weight x points / highest points); raw points total {total}")
                else:
                    fails.append(f"{tag}: highest points add up to {total}, but the stated maximum is {smax}")
        points_mode = stated in (None, "") or (smax is not None and smax == total)
        if weights and not weight_bad and total > 0 and points_mode:
            for n, w in weights.items():
                share = top_points[n] * 100 / total
                if abs(share - w) > Decimal("0.5"):
                    warns.append(f"{tag} / {n}: weight {w} percent, but {share.quantize(Decimal('0.1'))} percent "
                                 f"of the points; say which one the marks follow")
    else:
        nv.append(f"{tag}: total not checked, since some points could not be read")
    return len(fails) + len(nv) == before


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="a rubric .csv or .json, or a folder of them")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a CSV column (repeatable)")
    p.add_argument("--max", help="the stated maximum total points, when the file does not give one")
    p.add_argument("--require-weights", action="store_true", help="fail a rubric whose criteria have no weights")
    args = p.parse_args()

    src = pathlib.Path(args.source)
    if not src.exists():
        print(f"blocked: {src} does not exist")
        return 2
    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = (x.strip() for x in m.split("=", 1))
        if k not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(ALIASES)}")
            return 2
        mapping[k] = v
    if args.max is not None:
        try:
            number(args.max)
        except ValueError:
            print(f"blocked: --max {args.max!r} is not a number")
            return 2
    try:
        limits = load_limits()
    except (OSError, ValueError, KeyError) as exc:
        print(f"blocked: cannot read {LIMITS_FILE}: {exc}")
        return 2

    files = sorted(f for f in src.iterdir() if f.suffix.lower() in (".csv", ".json")) if src.is_dir() else [src]
    if not files:
        print(f"blocked: no rubric (.csv or .json) found in {src}")
        return 2
    out = {"fail": [], "nv": [], "warn": [], "info": []}
    clean = checked = 0
    for f in files:
        try:
            if f.suffix.lower() == ".json":
                rub = read_json(f)
            elif f.suffix.lower() == ".csv":
                rub, headers, missing = read_csv(f, mapping)
                if rub is None:
                    print(f"columns seen in {f.name}: {', '.join(headers) or '(none)'}")
                    print(f"blocked: no {' or '.join(missing)} column found in {f.name}; name it with "
                          + " ".join(f"--map {m}=<header>" for m in missing))
                    return 2
            else:
                print(f"blocked: {f.name} is not .csv or .json; export the rubric to CSV or JSON first")
                return 2
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            print(f"blocked: cannot read {f.name}: {exc}")
            return 2
        levels = sum(len(c["levels"]) for c in rub.criteria)
        print(f"checked: {rub.name}" + (f" ({rub.title})" if rub.title else "") + f": {len(rub.criteria)} criteria, {levels} levels")
        checked += 1
        if check(rub, limits, args, out):
            clean += 1

    print(f"checked and fine: {clean} of {checked} rubric(s)")
    for x in out["fail"]:
        print(f"FAIL {x}")
    for x in out["nv"]:
        print(f"NOT VERIFIED {x}")
    for x in out["warn"]:
        print(f"WARN {x}")
    for x in out["info"]:
        print(f"INFO {x}")
    print("note: limits come from references/rubric-limits.json (mstack defaults, unverified); "
          "whether the criteria are fair or valid is not checked")
    if out["fail"]:
        print(f"RESULT fail: {len(out['fail'])} problem(s)" + (f", {len(out['nv'])} not verified" if out["nv"] else ""))
        return 1
    if out["nv"]:
        print(f"RESULT not verified: {len(out['nv'])} item(s) could not be checked; those rubrics are not a pass")
        return 2
    print(f"RESULT pass: {checked} rubric(s), levels, points, descriptions, weights and total check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
