#!/usr/bin/env python3
"""Recompute every student's weighted total and letter grade from a gradebook CSV and a grading scheme. Read-only.

  gradebook_check.py gradebook.csv --scheme scheme.json
  gradebook_check.py gradebook.csv --scheme scheme.json --student-col "Learner" --total-col "Course %"
  gradebook_check.py gradebook.csv --scheme scheme.json --out computed.csv     (a NEW file; refuses to overwrite)

The gradebook: one row per student, one column per graded item (names as in the scheme). Optional columns:
  "<item> late"     days late for that item (also "<item>_late_days", "<item> days late")
  total             the stated weighted total in percent (also weighted_total, course_total, percent, final_percent)
  letter            the stated letter grade (also letter_grade, grade, final_grade)
Cells: a number, blank (missing), or EX / excused (left out of the student's category).

The scheme (JSON), see references/example-scheme.json:
  categories   {"Homework": {"weight": 30, "drop_lowest": 1, "within": "points", "items": {"HW1": 10, ...}}}
               items map to their maximum points; within = points (sum earned / sum max, default) or equal
               (mean of item percentages); drop_lowest drops the N lowest item percentages after late penalties
  missing      "zero" (a blank counts as 0) or "excluded" (left out like EX); without it, students with a
               blank are not verified
  late_penalty {"percent_per_day": 10, "max_percent": 50, "grace_days": 0, "of": "score" or "max"}
  scale        [{"letter": "A", "min": 90}, ...]  a total at or above min gets the letter (highest min first)
  round_before_letter   decimals the total is rounded to before the letter is chosen (default: not rounded)
  extra_credit          true lets a score above the item maximum count without failing (default false)

What it checks:
  scheme       category weights sum to 100, drop rules leave at least one item, scale mins are distinct
  scores       above the item maximum or below zero (fail), missing (listed), unreadable (not verified)
  totals       the stated total equals the recomputed one at the stated precision (plus --tolerance)
  letters      the stated letter equals the letter the scale gives for the recomputed total
A category with no counted items for a student has its weight spread over the others (a warning).
Computed totals are kept to 6 decimals. Amounts use Decimal, rounded half up.

This is arithmetic on the scheme the user gives. It does not judge whether the scheme or a grade is fair.

Exit codes: 0 = pass, 1 = fail (a wrong total or letter, a score out of range, a broken scheme),
            2 = not verified (a cell it cannot read, missing scores with no policy, late days with no rule,
                no stated total or letter to compare) or blocked (no file, no scheme, item columns missing).
The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

STUDENT = ["student", "student_id", "id", "name", "learner", "student_name"]
TOTAL = ["total", "weighted_total", "course_total", "percent", "final_percent", "total_percent", "overall"]
LETTER = ["letter", "letter_grade", "grade", "final_grade", "final_letter"]
EXCUSED = {"ex", "exc", "excused"}
SIX = Decimal("0.000001")


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def num(text):
    """Decimal, or None for blank, 'EX' for excused; ValueError if unreadable."""
    s = (text or "").strip()
    if s in ("", "-", "--"):
        return None
    if s.lower() in EXCUSED:
        return "EX"
    try:
        return Decimal(s.rstrip("%").replace(",", ""))
    except InvalidOperation:
        raise ValueError(s)


def places(text):
    s = text.strip().rstrip("%")
    return len(s.split(".", 1)[1]) if "." in s else 0


def q(d, n):
    return d.quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP)


def find_col(headers, wanted, given, taken):
    normed = {norm(h): h for h in headers}
    if given:
        if given in headers:
            return given
        return normed.get(norm(given), "")
    for w in wanted:
        if w in normed and normed[w] not in taken:
            return normed[w]
    return None


def letter_for(total, scale):
    for entry in scale:
        if total >= entry[1]:
            return entry[0]
    return None


def load_scheme(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("categories"), dict) or not data["categories"]:
        raise ValueError("no 'categories' object")
    cats = {}
    for name, c in data["categories"].items():
        if not isinstance(c, dict) or not isinstance(c.get("items"), dict) or not c["items"]:
            raise ValueError(f"category {name!r} has no 'items'")
        items = {}
        for item, mx in c["items"].items():
            mx = mx.get("max", mx.get("value")) if isinstance(mx, dict) else mx
            items[str(item)] = Decimal(str(mx))
            if items[str(item)] <= 0:
                raise ValueError(f"item {item!r} has a maximum of {mx}")
        within = str(c.get("within", "points")).lower()
        if within not in ("points", "equal"):
            raise ValueError(f"category {name!r}: within must be points or equal")
        cats[name] = {"weight": Decimal(str(c.get("weight", "0"))), "drop": int(c.get("drop_lowest", 0) or 0),
                      "within": within, "items": items}
    scale = []
    for e in data.get("scale") or []:
        scale.append((str(e["letter"]).strip(), Decimal(str(e["min"]))))
    scale.sort(key=lambda t: t[1], reverse=True)
    late = data.get("late_penalty")
    if late:
        late = {"ppd": Decimal(str(late.get("percent_per_day", 0))),
                "cap": Decimal(str(late["max_percent"])) if late.get("max_percent") is not None else None,
                "grace": Decimal(str(late.get("grace_days", 0))), "of": str(late.get("of", "score")).lower()}
        if late["of"] not in ("score", "max"):
            raise ValueError("late_penalty.of must be score or max")
    missing = data.get("missing")
    if missing is not None and str(missing).lower() not in ("zero", "excluded"):
        raise ValueError("missing must be zero or excluded")
    rbl = data.get("round_before_letter")
    return {"cats": cats, "scale": scale, "late": late, "missing": None if missing is None else str(missing).lower(),
            "rbl": None if rbl is None else int(rbl), "extra": bool(data.get("extra_credit", False))}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("gradebook", help="CSV with one row per student and one column per graded item")
    p.add_argument("--scheme", help="JSON grading scheme: categories, weights, drops, late rule, scale")
    p.add_argument("--student-col", help="header of the student column (default: found by name)")
    p.add_argument("--total-col", help="header of the stated total column")
    p.add_argument("--letter-col", help="header of the stated letter column")
    p.add_argument("--tolerance", default="0", help="extra difference accepted on totals, in percent points (default 0)")
    p.add_argument("--out", help="write the computed totals to this NEW CSV file (refuses to overwrite)")
    args = p.parse_args()

    src = pathlib.Path(args.gradebook)
    if not src.is_file():
        print(f"blocked: {src} does not exist or is not a file")
        return 2
    if not args.scheme:
        print("blocked: no --scheme given; the weights, drops and scale are needed to recompute anything")
        return 2
    try:
        sch = load_scheme(args.scheme)
    except (OSError, ValueError, KeyError, TypeError, InvalidOperation) as exc:
        print(f"blocked: cannot use the scheme {args.scheme}: {exc}")
        return 2
    try:
        tol = Decimal(args.tolerance)
    except InvalidOperation:
        print(f"blocked: --tolerance {args.tolerance!r} is not a number")
        return 2
    out = pathlib.Path(args.out) if args.out else None
    if out and out.exists():
        print(f"blocked: {out} exists; the output is never overwritten, give a new file name")
        return 2
    try:
        with open(src, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2

    normed = {norm(h): h for h in headers}
    item_col, late_col, absent = {}, {}, []
    for cat in sch["cats"].values():
        for item in cat["items"]:
            h = item if item in headers else normed.get(norm(item))
            if h is None:
                absent.append(item)
                continue
            item_col[item] = h
            for suffix in ("_late", "_late_days", "_days_late"):
                if norm(item) + suffix in normed:
                    late_col[item] = normed[norm(item) + suffix]
                    break
    if absent:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: item column(s) in the scheme but not in the gradebook: {', '.join(absent)}")
        return 2
    used = set(item_col.values()) | set(late_col.values())
    scol = find_col(headers, STUDENT, args.student_col, used)
    if not scol:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print("blocked: no student column found; name it with --student-col")
        return 2
    used.add(scol)
    tcol = find_col(headers, TOTAL, args.total_col, used)
    lcol = find_col(headers, LETTER, args.letter_col, used | {tcol})
    for flag, val in (("--total-col", args.total_col and tcol), ("--letter-col", args.letter_col and lcol)):
        if val == "":
            print(f"columns seen: {', '.join(headers)}")
            print(f"blocked: {flag} names a column that is not in the gradebook")
            return 2
    if not rows:
        print(f"blocked: no student rows in {src}")
        return 2

    fails, unverified, warns, info, listed = [], [], [], [], []
    wsum = sum(c["weight"] for c in sch["cats"].values())
    print(f"gradebook check: {len(rows)} students from {src}, scheme {args.scheme}")
    print("categories: " + "; ".join(f"{n} {c['weight']}% ({len(c['items'])} items, drop {c['drop']}, {c['within']})"
                                     for n, c in sch["cats"].items()))
    late_txt = "none" if not sch["late"] else (f"{sch['late']['ppd']}% of the {sch['late']['of']} per day"
                                               + (f", cap {sch['late']['cap']}%" if sch["late"]["cap"] is not None else "")
                                               + (f", {sch['late']['grace']} grace days" if sch["late"]["grace"] else ""))
    print(f"late rule: {late_txt}; missing: {sch['missing'] or 'no policy'}; "
          f"letter from total {'rounded to ' + str(sch['rbl']) + ' decimals' if sch['rbl'] is not None else 'not rounded'}")
    print(f"stated columns: total {tcol or '(none)'}, letter {lcol or '(none)'}")
    if wsum != 100:
        fails.append(f"scheme: category weights sum to {wsum}, not 100")
    for n, c in sch["cats"].items():
        if c["drop"] >= len(c["items"]):
            fails.append(f"scheme: {n} drops {c['drop']} of {len(c['items'])} items, leaving none")
    mins = [m for _, m in sch["scale"]]
    if len(set(mins)) != len(mins):
        fails.append("scheme: two letters in the scale share the same minimum")
    extra_cols = [h for h in headers if h not in used and h not in (tcol, lcol)]
    if extra_cols:
        warns.append(f"column(s) not in the scheme, ignored: {', '.join(extra_cols)}")

    computed_rows, checked, fine = [], 0, 0
    for i, row in enumerate(rows, 2):
        sid = (row.get(scol) or "").strip() or f"row {i}"
        bad, nv = [], []
        cat_pct = {}
        for cname, cat in sch["cats"].items():
            pcts = []
            for item, mx in cat["items"].items():
                raw = row.get(item_col[item])
                try:
                    v = num(raw)
                except ValueError:
                    nv.append(f"{item} cell {raw!r} is not a number")
                    continue
                if v == "EX":
                    info.append(f"{sid} {item}: excused, left out")
                    continue
                if v is None:
                    pol = sch["missing"]
                    listed.append(f"{sid} {item}" + (f" (counted as {'0' if pol == 'zero' else 'left out'})" if pol else
                                                     " (no missing policy in the scheme)"))
                    if pol is None:
                        nv.append(f"{item} is blank and the scheme has no missing policy")
                        continue
                    if pol == "excluded":
                        continue
                    v = Decimal(0)
                if v < 0:
                    bad.append(f"{item} score {v} is below zero")
                elif v > mx:
                    if sch["extra"]:
                        info.append(f"{sid} {item}: {v} of {mx}, extra credit allowed by the scheme")
                    else:
                        bad.append(f"{item} score {v} is above the maximum {mx}")
                if item in late_col:
                    raw_late = row.get(late_col[item])
                    try:
                        days = num(raw_late)
                    except ValueError:
                        nv.append(f"{item} late cell {raw_late!r} is not a number")
                        continue
                    if isinstance(days, Decimal) and days > 0:
                        if not sch["late"]:
                            nv.append(f"{item} is {days} days late and the scheme has no late_penalty")
                            continue
                        lt = sch["late"]
                        pct = max(Decimal(0), days - lt["grace"]) * lt["ppd"]
                        if lt["cap"] is not None:
                            pct = min(pct, lt["cap"])
                        base = v if lt["of"] == "score" else mx
                        nv_score = max(Decimal(0), v - base * pct / 100)
                        info.append(f"{sid} {item}: {days} days late, -{q(pct, 2)}% of the {lt['of']}: {v} -> {q(nv_score, 4).normalize()}")
                        v = nv_score
                pcts.append((v / mx, v, mx, item))
            if cat["drop"] and pcts:
                keep = sorted(pcts, key=lambda t: t[0])
                dropped, pcts = keep[:cat["drop"]], keep[cat["drop"]:]
                for d in dropped:
                    info.append(f"{sid} {cname}: dropped {d[3]} ({q(d[0] * 100, 2)}%)")
            if not pcts:
                continue
            if cat["within"] == "equal":
                cat_pct[cname] = sum(t[0] for t in pcts) / len(pcts) * 100
            else:
                cat_pct[cname] = sum(t[1] for t in pcts) / sum(t[2] for t in pcts) * 100
        total = letter = None
        if not nv:
            ws = sum(sch["cats"][c]["weight"] for c in cat_pct)
            skipped = [c for c in sch["cats"] if c not in cat_pct]
            if skipped and cat_pct:
                warns.append(f"{sid}: no counted items in {', '.join(skipped)}; its weight is spread over the others")
            if not cat_pct or ws == 0:
                nv.append("no counted scores, so no total")
            else:
                total = q(sum(sch["cats"][c]["weight"] * cat_pct[c] for c in cat_pct) / ws, 6)
                if sch["scale"]:
                    basis = q(total, sch["rbl"]) if sch["rbl"] is not None else total
                    letter = letter_for(basis, sch["scale"])
                    if letter is None:
                        bad.append(f"total {q(total, 2)} is below the lowest minimum in the scale, so it has no letter")
        st_total = (row.get(tcol) or "").strip() if tcol else ""
        st_letter = (row.get(lcol) or "").strip() if lcol else ""
        if total is not None:
            if tcol:
                if not st_total:
                    nv.append("stated total is blank")
                else:
                    try:
                        sv = Decimal(st_total.rstrip("%").replace(",", ""))
                        if abs(sv - q(total, places(st_total))) > tol:
                            bad.append(f"total says {st_total}, recomputed {q(total, max(2, places(st_total)))}")
                    except InvalidOperation:
                        nv.append(f"stated total {st_total!r} is not a number")
            if lcol:
                if not sch["scale"]:
                    nv.append("a letter is stated but the scheme has no scale")
                elif not st_letter:
                    nv.append("stated letter is blank")
                elif letter is not None and st_letter != letter:
                    bad.append(f"letter says {st_letter}, the scale gives {letter} for {q(total, 2)}")
            if not tcol and not lcol:
                nv.append(f"no stated total or letter to compare (recomputed {q(total, 2)}{' ' + letter if letter else ''})")
        computed_rows.append({"student": sid, "computed_total": "" if total is None else str(q(total, 2)),
                              "computed_letter": letter or "", "stated_total": st_total, "stated_letter": st_letter,
                              **{f"{c}_percent": str(q(v, 2)) for c, v in cat_pct.items()}})
        checked += 1
        for b in bad:
            fails.append(f"{sid}: {b}")
        for n in nv:
            unverified.append(f"{sid}: {n}")
        if not bad and not nv:
            fine += 1

    if out:
        cols = []
        for r in computed_rows:
            cols += [k for k in r if k not in cols]
        try:
            with open(out, "x", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=cols)
                w.writeheader()
                w.writerows(computed_rows)
            print(f"wrote {out} (new file)")
        except OSError as exc:
            print(f"blocked: cannot write {out}: {exc}")
            return 2

    print(f"checked and fine: {fine} of {checked} students")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in listed:
        print(f"MISSING {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: arithmetic against the given scheme only; whether the scheme or a grade is fair is not judged")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those students are not a pass")
        return 2
    print(f"RESULT pass: {checked} students, totals and letters match the scheme"
          + (f"; {len(listed)} missing score(s) listed" if listed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
