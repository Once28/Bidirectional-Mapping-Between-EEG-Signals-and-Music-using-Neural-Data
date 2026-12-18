#!/usr/bin/env python3
"""Check an interview kit: every question maps to a role skill and has a rubric with defined levels, every role
skill is covered, and no question is given to two interviewers (or twice to one). Read-only.

  interview_kit_check.py kit.json                     one kit as JSON (format below)
  interview_kit_check.py kits/                        a folder of .json kits, each checked on its own
  interview_kit_check.py questions.csv --skills skills.txt
  interview_kit_check.py kit.json --skills skills.json --min-levels 4

Kit JSON:
  {"role": "Backend Engineer",
   "skills": ["API design", "SQL", "Debugging"],
   "questions": [
     {"id": "Q1", "text": "Design an API for ...", "skill": "API design", "interviewer": "Interviewer A",
      "rubric": {"1": "No structure", "2": "Works but ...", "3": "Clear resources, versioning, errors"}}]}
  "skill" may be a list. "rubric" may be an object of level -> text, or a list of {"level", "text"} objects.
  Interviewers may also be given as "interviewers": [{"name": "Interviewer A", "questions": ["Q1", "Q2"]}];
  the question ids are then looked up in "questions".

CSV: one row per question. Columns id, question (or text), skill, interviewer, and one column per rubric level
whose header starts with "rubric" or "level" (rubric_1, level_strong ...). Several skills in one cell are split
on ";". A CSV has no skill list, so --skills is needed (a .json list, or a .txt file with one skill per line).

What it checks:
  skill map    each question names a skill, and each named skill is in the role's skill list (case and spacing
               ignored)
  rubric       each question has a rubric with at least --min-levels levels (default from
               references/kit-rules.json), each level has text that is not a placeholder (TBD, TODO ...), and no
               two levels of one rubric have the same text
  coverage     each role skill has at least one question
  duplicates   question ids are unique; the same question (same id, or the same text after lower-casing and
               dropping punctuation) is not given to two interviewers or twice to one interviewer
  near copies  two different interviewers' questions whose texts are very similar: a WARN, a person decides
Questions with no interviewer are NOT VERIFIED for the duplicate check.

It checks the structure of the kit only. It does not judge whether a question is lawful or fair to ask (for
example about age, family or health). Not legal or HR advice; a qualified person signs off.

Exit codes: 0 = pass, 1 = fail (unmapped question, missing or thin rubric, uncovered skill, duplicate question),
            2 = not verified (a question with no interviewer) or blocked (no kit, unreadable file, no skill list,
                no questions). The last line printed is the result.
"""
import argparse
import csv
import difflib
import json
import pathlib
import re
import sys
from decimal import Decimal

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "kit-rules.json"


def norm(text):
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def text_key(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


class Blocked(Exception):
    pass


def load_rules():
    data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    return {k: v["value"] for k, v in data.items()}, [k for k, v in data.items() if not v.get("verified")]


def load_skills(path):
    p = pathlib.Path(path)
    if not p.is_file():
        raise Blocked(f"skills file {p} does not exist")
    raw = p.read_text(encoding="utf-8-sig")
    if p.suffix.lower() == ".json":
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise Blocked(f"skills file {p.name} is not valid JSON: {exc}")
        if isinstance(data, dict):
            data = data.get("skills", [])
        if not isinstance(data, list):
            raise Blocked(f"skills file {p.name} has no list of skills")
        return [str(s).strip() for s in data if str(s).strip()]
    return [ln.strip().lstrip("-* ").strip() for ln in raw.splitlines() if ln.strip() and not ln.startswith("#")]


def as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [s.strip() for s in str(value).split(";") if s.strip()]


def rubric_levels(rubric):
    """Return list of (level, text)."""
    if isinstance(rubric, dict):
        return [(str(k), "" if v is None else str(v).strip()) for k, v in rubric.items()]
    if isinstance(rubric, list):
        out = []
        for i, item in enumerate(rubric, 1):
            if isinstance(item, dict):
                out.append((str(item.get("level", i)), str(item.get("text", item.get("description", "")) or "").strip()))
            else:
                out.append((str(i), str(item or "").strip()))
        return out
    return []


def kit_from_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError) as exc:
        raise Blocked(f"{path.name} could not be read as JSON: {exc}")
    if not isinstance(data, dict):
        raise Blocked(f"{path.name} is not a kit object")
    questions = []
    for i, q in enumerate(data.get("questions") or [], 1):
        if not isinstance(q, dict):
            continue
        questions.append({"id": str(q.get("id") or f"#{i}"), "text": str(q.get("text") or q.get("question") or "").strip(),
                          "skills": as_list(q.get("skill", q.get("skills"))),
                          "interviewers": as_list(q.get("interviewer", q.get("interviewers"))),
                          "levels": rubric_levels(q.get("rubric")) if q.get("rubric") is not None else None})
    by_id = {}
    for q in questions:
        by_id.setdefault(q["id"], q)
    unknown_refs = []
    for iv in data.get("interviewers") or []:
        if not isinstance(iv, dict):
            continue
        name = str(iv.get("name") or "").strip()
        for qid in iv.get("questions") or []:
            q = by_id.get(str(qid))
            if q is None:
                unknown_refs.append(f"{name or '?'} is given question {qid}, which is not in the kit")
            elif name and norm(name) not in {norm(n) for n in q["interviewers"]}:
                # the same person named on the question and in the list is one assignment, not two
                q["interviewers"].append(name)
    return {"role": str(data.get("role") or path.stem), "skills": as_list(data.get("skills")),
            "questions": questions, "unknown_refs": unknown_refs, "source": path.name}


def kit_from_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    low = {h.strip().lower(): h for h in headers}
    col = lambda *names: next((low[n] for n in names if n in low), None)
    c_id, c_text = col("id", "question_id", "qid"), col("question", "text", "question_text")
    c_skill, c_iv = col("skill", "skills"), col("interviewer", "interviewers", "assigned_to")
    level_cols = [h for h in headers if h.strip().lower().startswith(("rubric", "level"))]
    if not c_text or not c_skill:
        raise Blocked(f"{path.name}: need a question and a skill column; columns seen: {', '.join(headers)}")
    questions = []
    for i, row in enumerate(rows, 2):
        get = lambda c: (row.get(c) or "").strip() if c else ""
        if not get(c_text) and not get(c_id):
            continue
        levels = [(h, get(h)) for h in level_cols]
        if not any(t for _, t in levels):
            levels = None
        questions.append({"id": get(c_id) or f"row {i}", "text": get(c_text), "skills": as_list(get(c_skill)),
                          "interviewers": as_list(get(c_iv)), "levels": levels})
    return {"role": path.stem, "skills": [], "questions": questions, "unknown_refs": [], "source": path.name}


def check_kit(kit, rules, out):
    """Return (fails, not_verified, warns)."""
    fails, nv, warns = [], [], []
    skills = kit["skills"]
    known = {norm(s): s for s in skills}
    min_levels = int(rules["min_levels"])
    placeholders = {norm(p) for p in rules["placeholder_words"]}
    ratio = Decimal(str(rules["near_duplicate_ratio"]))
    qs = kit["questions"]
    out(f"kit {kit['source']} (role {kit['role']}): {len(qs)} questions, {len(skills)} role skills")

    covered = set()
    for q in qs:
        label = q["id"]
        if not q["skills"]:
            fails.append(f"{label}: names no skill")
        for s in q["skills"]:
            if norm(s) in known:
                covered.add(norm(s))
            else:
                fails.append(f"{label}: skill \"{s}\" is not in the role's skill list")
        levels = q["levels"]
        if levels is None:
            fails.append(f"{label}: has no scoring rubric")
            continue
        written = [(lv, t) for lv, t in levels if t and norm(t) not in placeholders]
        empty = [lv for lv, t in levels if not t or norm(t) in placeholders]
        if empty:
            fails.append(f"{label}: rubric level(s) {', '.join(empty)} have no real description")
        if len(levels) < min_levels:
            fails.append(f"{label}: rubric has {len(levels)} level(s), needs at least {min_levels}")
        seen = {}
        for lv, t in written:
            if norm(t) in seen:
                fails.append(f"{label}: rubric levels {seen[norm(t)]} and {lv} have the same text")
            else:
                seen[norm(t)] = lv

    uncovered = [s for s in skills if norm(s) not in covered]
    for s in uncovered:
        fails.append(f"skill \"{s}\" has no question")
    out(f"coverage: {len(skills) - len(uncovered)} of {len(skills)} role skills have at least one question")

    for ref in kit["unknown_refs"]:
        fails.append(ref)

    ids = {}
    for q in qs:
        ids.setdefault(q["id"], []).append(q)
    for qid, group in ids.items():
        if len(group) > 1 and len({text_key(g["text"]) for g in group}) > 1:
            fails.append(f"{qid}: id used for {len(group)} different questions")

    # the same question (same text) handed out more than once
    holders = {}
    for q in qs:
        key = text_key(q["text"]) or f"id:{q['id']}"
        for iv in q["interviewers"]:
            holders.setdefault(key, []).append((iv, q["id"]))
        if not q["interviewers"]:
            nv.append(f"{q['id']}: no interviewer, so it could not be checked for duplicates")
    dup_count = 0
    for key, pairs in holders.items():
        names = [iv for iv, _ in pairs]
        if len(pairs) > 1:
            dup_count += 1
            ids_txt = ", ".join(sorted({qid for _, qid in pairs}))
            twice = sorted({n for n in names if names.count(n) > 1})
            if len(set(names)) > 1:
                fails.append(f"{ids_txt}: same question given to {len(set(names))} interviewers ({', '.join(sorted(set(names)))})")
            if twice:
                fails.append(f"{ids_txt}: given twice to {', '.join(twice)}")
    out(f"duplicates: {dup_count} question(s) handed out more than once")

    assigned = [q for q in qs if q["interviewers"] and q["text"]]
    for i, a in enumerate(assigned):
        for b in assigned[i + 1:]:
            ka, kb = text_key(a["text"]), text_key(b["text"])
            if ka == kb or set(a["interviewers"]) == set(b["interviewers"]):
                continue
            r = Decimal(str(round(difflib.SequenceMatcher(None, ka, kb).ratio(), 2)))
            if r >= ratio:
                warns.append(f"{a['id']} ({', '.join(a['interviewers'])}) and {b['id']} ({', '.join(b['interviewers'])}) "
                             f"are {r} similar; check they do not ask the same thing")
    return fails, nv, warns


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kit", help="a kit .json, a questions .csv, or a folder of .json kits")
    ap.add_argument("--skills", help="the role's skill list (.json list or .txt one per line); overrides the kit's")
    ap.add_argument("--min-levels", type=int, help="fewest rubric levels a question needs")
    args = ap.parse_args()

    rules, unverified = load_rules()
    if args.min_levels is not None:
        rules["min_levels"] = args.min_levels
    print(f"rules: {RULES_FILE.name}: min levels {rules['min_levels']}, near-copy ratio {rules['near_duplicate_ratio']}"
          + (f" (mstack defaults, not from an official source: {', '.join(unverified)})" if unverified else ""))

    path = pathlib.Path(args.kit)
    try:
        if not path.exists():
            raise Blocked(f"{path} does not exist")
        if path.is_dir():
            files = sorted(path.glob("*.json"))
            if not files:
                raise Blocked(f"no interview kits (.json) in {path}")
            kits = [kit_from_json(f) for f in files]
        elif path.suffix.lower() == ".csv":
            kits = [kit_from_csv(path)]
        else:
            kits = [kit_from_json(path)]
        override = load_skills(args.skills) if args.skills else None
        for k in kits:
            if override is not None:
                k["skills"] = override
            if not k["skills"]:
                raise Blocked(f"{k['source']} has no role skill list; give one with --skills")
            if not k["questions"]:
                raise Blocked(f"{k['source']} has no questions")
    except Blocked as exc:
        print(f"blocked: {exc}")
        return 2

    fails, nv, warns = [], [], []
    for k in kits:
        f, n, w = check_kit(k, rules, print)
        pre = f"{k['source']}: " if len(kits) > 1 else ""
        fails += [pre + x for x in f]
        nv += [pre + x for x in n]
        warns += [pre + x for x in w]
    for x in fails:
        print(f"FAIL {x}")
    for x in nv:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    print("checked structure only: not whether a question is lawful or fair to ask; a qualified person signs off")
    total_q = sum(len(k["questions"]) for k in kits)
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s) in {total_q} question(s)")
        return 1
    if nv:
        print(f"RESULT not verified: {len(nv)} question(s) have no interviewer")
        return 2
    print(f"RESULT pass: {total_q} question(s) in {len(kits)} kit(s) mapped, scored and covered, no duplicates")
    return 0


if __name__ == "__main__":
    sys.exit(main())
