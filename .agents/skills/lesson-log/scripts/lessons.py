#!/usr/bin/env python3
"""Keep a per-skill log of what went wrong in mstack skill runs, one JSON line per lesson, append only.

Commands:
  add      append one lesson: --skill, --kind, --what, --why and optional --evidence. A lesson with the same
           what and why for the same skill is not added again; a repeat line is appended so it counts twice.
           Refuses a field over the limit in references/limits.json (300 characters), text that looks like a
           secret, a token, an email address or a long card or account number, and a file inside a plugin folder.
  list     print lessons grouped by skill and kind, with how many times each was seen. --skill and --kind filter.
  summary  print the most repeated lessons for one skill, in the form a skill-evolve run reads.
           --json NEW_FILE writes the same as JSON to a new file and refuses to overwrite.
  check    validate every line: JSON, fields, kinds, dates, ids, repeat links, lengths, secrets.

The default file is .mstack/lessons.jsonl under the current folder (the user's project). Lines are never
rewritten or removed; a fix is a new lesson. No network.

Line shapes:
  {"id": "L-0001", "date": "2026-12-11", "skill": "runway", "kind": "wrong-verdict",
   "what": "...", "why": "...", "evidence": "..."}          (evidence optional)
  {"repeat": "L-0001", "date": "2026-12-12", "evidence": "..."}    (evidence optional)

Exit codes: 0 pass, 1 fail (check found a bad line), 2 not verified or blocked (refused input, missing
file to check, unreadable lines in list or summary). The last line printed is RESULT ... or blocked: ...
"""
import argparse
import datetime
import json
import os
import pathlib
import re
import sys

try:
    import fcntl
except ImportError:  # Windows: no advisory lock, appends still go to the end of the file
    fcntl = None

HERE = pathlib.Path(__file__).resolve().parent
PACK_ROOT = HERE.parents[2]
KINDS = ["wrong-verdict", "missed-trigger", "false-trigger", "blocked", "unclear-step", "other"]
SKILL_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+){0,3}$")
ID = re.compile(r"^L-\d{4,}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LESSON_KEYS = {"id", "date", "skill", "kind", "what", "why", "evidence"}
REPEAT_KEYS = {"repeat", "date", "evidence"}
SECRETS = [
    (r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA)[0-9A-Z]{16}\b", "an AWS access key"),
    (r"(?<![A-Za-z0-9/+])(?=[A-Za-z0-9/+]*\d)(?=[A-Za-z0-9/+]*[a-z])(?=[A-Za-z0-9/+]*[A-Z])(?=[A-Za-z0-9/+]*/)"
     r"[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+])", "an AWS secret key"),
    (r"\bAIza[0-9A-Za-z_-]{30,}", "a Google API key"),
    (r"\bhf_[A-Za-z0-9]{20,}", "a Hugging Face token"),
    (r"\bxapp-[A-Za-z0-9-]{10,}", "a Slack token"),
    (r"\b(sk|rk|pk)[-_](live|test|ant|proj)?[-_]?[A-Za-z0-9_-]{16,}", "an API key"),
    (r"\bgh[pousr]_[A-Za-z0-9]{20,}", "a GitHub token"),
    (r"\bgithub_pat_[A-Za-z0-9_]{20,}", "a GitHub token"),
    (r"\bxox[baprs]-[A-Za-z0-9-]{10,}", "a Slack token"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "a private key"),
    (r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}", "a signed token"),
    (r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}", "a bearer token"),
    (r"(?i)\b(password|passwd|passphrase|secret|token|api[ _-]?key)\b\s*(is|[:=])\s*['\"]?(?=[^\s'\"]*[\d_\-!@#$%^&*])[^\s'\"]{6,}", "a credential value"),
    (r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "an email address"),
    (r"\b(?:\d[ -]?){13,19}\b", "a long card or account number"),
    (r"\b(?=[A-Za-z0-9_]*\d)(?=[A-Za-z0-9_]*[A-Za-z])[A-Za-z0-9_]{32,}\b", "a long random-looking string (a key or token?)"),
]


def limits():
    data = {}
    try:
        data = json.loads((HERE.parent / "references" / "limits.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    max_chars = data.get("max_field_chars", {}).get("value", 300)
    top = data.get("summary_top", {}).get("value", 5)
    return int(max_chars), int(top)


MAX_CHARS, TOP = limits()


def done(code, text):
    print(text)
    return code


def find_secret(text):
    for pattern, label in SECRETS:
        if re.search(pattern, text):
            return label
    return None


def norm(text):
    return " ".join(text.lower().split()).rstrip(".")


def inside_plugin(path):
    resolved = path.resolve()
    roots = [PACK_ROOT]
    env = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if env:
        roots.append(pathlib.Path(env).resolve())
    for root in roots:
        if resolved == root or root in resolved.parents:
            return str(root)
    parts = resolved.parts
    for i in range(len(parts) - 1):
        if parts[i] == ".claude" and parts[i + 1] == "plugins":
            return str(pathlib.Path(*parts[: i + 2]))
    return None


def valid_date(text):
    if not isinstance(text, str) or not DATE.match(text):
        return "date is not YYYY-MM-DD"
    try:
        day = datetime.date.fromisoformat(text)
    except ValueError:
        return f"date '{text}' is not a real day"
    if day > datetime.date.today():
        return f"date '{text}' is in the future"
    return None


def field_problem(name, value, required=True):
    if value is None:
        return f"{name} is missing" if required else None
    if not isinstance(value, str):
        return f"{name} is not text"
    if required and not value.strip():
        return f"{name} is empty"
    if len(value) > MAX_CHARS:
        return f"{name} is {len(value)} characters; the limit is {MAX_CHARS}"
    if "\n" in value or "\r" in value:
        return f"{name} has a line break; one sentence per field"
    label = find_secret(value)
    if label:
        return f"{name} looks like it holds {label}; describe it without the value"
    return None


def check_entry(obj, known_ids):
    """Return a list of problems for one parsed line. known_ids holds lesson ids seen on earlier lines."""
    if not isinstance(obj, dict):
        return ["not a JSON object"]
    problems = []
    if "repeat" in obj:
        extra = set(obj) - REPEAT_KEYS
        if extra:
            problems.append(f"unknown field(s) {', '.join(sorted(extra))}")
        if obj["repeat"] not in known_ids:
            problems.append(f"repeat of '{obj['repeat']}', which is not an earlier lesson")
    else:
        extra = set(obj) - LESSON_KEYS
        if extra:
            problems.append(f"unknown field(s) {', '.join(sorted(extra))}")
        lid = obj.get("id")
        if not isinstance(lid, str) or not ID.match(lid):
            problems.append("id is missing or not like L-0001")
        elif lid in known_ids:
            problems.append(f"id {lid} is used on an earlier line")
        skill = obj.get("skill")
        if not isinstance(skill, str) or not SKILL_NAME.match(skill):
            problems.append("skill is missing or not a skill name (lower case, hyphens)")
        if obj.get("kind") not in KINDS:
            problems.append(f"kind '{obj.get('kind')}' is not one of {', '.join(KINDS)}")
        for name in ("what", "why"):
            p = field_problem(name, obj.get(name))
            if p:
                problems.append(p)
    p = valid_date(obj.get("date"))
    if p:
        problems.append(p)
    p = field_problem("evidence", obj.get("evidence"), required=False)
    if p:
        problems.append(p)
    return problems


def read(path):
    """Parse the file. Returns (lessons by id in order, bad lines [(number, problems)], line count)."""
    return parse(path.read_text(encoding="utf-8"))


def parse(text):
    """Parse the text of a lessons file; see read()."""
    lessons, bad, count = {}, [], 0
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            bad.append((number, ["blank line"]))
            continue
        count += 1
        try:
            obj = json.loads(raw)
        except ValueError as exc:
            bad.append((number, [f"not valid JSON ({exc.msg})"]))
            continue
        problems = check_entry(obj, lessons)
        if problems:
            bad.append((number, problems))
            continue
        if "repeat" in obj:
            entry = lessons[obj["repeat"]]
            entry["count"] += 1
            entry["last"] = max(entry["last"], obj["date"])
            if obj.get("evidence"):
                entry["evidence"].append(obj["evidence"])
        else:
            lessons[obj["id"]] = {
                "id": obj["id"], "skill": obj["skill"], "kind": obj["kind"], "what": obj["what"],
                "why": obj["why"], "count": 1, "first": obj["date"], "last": obj["date"],
                "evidence": [obj["evidence"]] if obj.get("evidence") else [],
            }
    return lessons, bad, count


def append_locked(handle, obj):
    """Append one line at the end of an open, locked lessons file; earlier bytes are never touched."""
    line = json.dumps(obj, ensure_ascii=False) + "\n"
    handle.seek(0, os.SEEK_END)
    if handle.tell() > 0:
        handle.seek(handle.tell() - 1)
        if handle.read(1) != "\n":
            handle.write("\n")
    handle.write(line)
    handle.flush()


def cmd_add(args):
    path = pathlib.Path(args.file)
    root = inside_plugin(path)
    if root:
        return done(2, f"blocked: {path} is inside a plugin folder ({root}); lessons belong in the user's project, "
                       "for example .mstack/lessons.jsonl")
    if not SKILL_NAME.match(args.skill):
        return done(2, f"blocked: '{args.skill}' is not a skill name (lower case words joined by hyphens)")
    for name in ("what", "why", "evidence"):
        value = getattr(args, name)
        p = field_problem(name, value, required=name != "evidence")
        if p:
            return done(2, f"blocked: {p}. Nothing was written.")
    date = args.date or datetime.date.today().isoformat()
    p = valid_date(date)
    if p:
        return done(2, f"blocked: --date: {p}")
    if path.exists() and not path.is_file():
        return done(2, f"blocked: {path} is not a file")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Read, decide and append under one lock, so two sessions adding at once cannot both take the same id.
    with open(path, "a+", encoding="utf-8") as handle:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            handle.seek(0)
            lessons, bad, _ = parse(handle.read())
            return add_locked(handle, path, args, date, lessons, bad)
        finally:
            if fcntl:
                fcntl.flock(handle, fcntl.LOCK_UN)


def add_locked(handle, path, args, date, lessons, bad):
    if bad:
        for number, problems in bad[:5]:
            print(f"line {number}: {'; '.join(problems)}")
        return done(2, f"blocked: {path} has {len(bad)} bad line(s); run check and fix them before adding. "
                       "Nothing was written.")
    for entry in lessons.values():
        if entry["skill"] == args.skill and norm(entry["what"]) == norm(args.what) and norm(entry["why"]) == norm(args.why):
            obj = {"repeat": entry["id"], "date": date}
            if args.evidence:
                obj["evidence"] = args.evidence
            append_locked(handle, obj)
            print(f"same lesson as {entry['id']} for {args.skill}; appended a repeat line, now seen {entry['count'] + 1} times")
            print(f"file: {path}")
            return done(0, f"RESULT pass: counted {entry['id']} again")
    numbers = [int(i.split("-")[1]) for i in lessons]
    lid = f"L-{(max(numbers) + 1 if numbers else 1):04d}"
    obj = {"id": lid, "date": date, "skill": args.skill, "kind": args.kind, "what": args.what.strip(), "why": args.why.strip()}
    if args.evidence:
        obj["evidence"] = args.evidence.strip()
    append_locked(handle, obj)
    print(f"added {lid} for {args.skill} ({args.kind})")
    print(f"file: {path}")
    return done(0, f"RESULT pass: added {lid}")


def load_for_reading(path):
    if not path.exists():
        return None, None
    if not path.is_file():
        raise ValueError(f"{path} is not a file")
    lessons, bad, _ = read(path)
    return lessons, bad


def report_bad(bad):
    for number, problems in bad:
        print(f"skipped line {number}: {'; '.join(problems)}")


def cmd_list(args):
    path = pathlib.Path(args.file)
    try:
        lessons, bad = load_for_reading(path)
    except ValueError as exc:
        return done(2, f"blocked: {exc}")
    if lessons is None:
        return done(0, f"RESULT pass: no lessons file at {path}, nothing recorded yet")
    chosen = [e for e in lessons.values() if (not args.skill or e["skill"] == args.skill) and (not args.kind or e["kind"] == args.kind)]
    groups = {}
    for entry in chosen:
        groups.setdefault(entry["skill"], {}).setdefault(entry["kind"], []).append(entry)
    print(f"file: {path}")
    for skill in sorted(groups):
        entries = [e for k in groups[skill].values() for e in k]
        print(f"{skill}: {len(entries)} lesson(s), seen {sum(e['count'] for e in entries)} time(s)")
        for kind in KINDS:
            if kind not in groups[skill]:
                continue
            items = sorted(groups[skill][kind], key=lambda e: (-e["count"], e["id"]))
            print(f"  {kind}: {len(items)} lesson(s), seen {sum(e['count'] for e in items)} time(s)")
            for e in items:
                print(f"    {e['id']} x{e['count']} ({e['first']}..{e['last']}): {e['what']} | why: {e['why']}")
    report_bad(bad)
    total = len(chosen)
    if bad:
        return done(2, f"RESULT not verified: {len(bad)} line(s) could not be read; run check")
    return done(0, f"RESULT pass: {total} lesson(s) in {len(groups)} skill(s)")


def cmd_summary(args):
    path = pathlib.Path(args.file)
    if args.json and pathlib.Path(args.json).exists():
        return done(2, f"blocked: {args.json} exists; give a new file name")
    try:
        lessons, bad = load_for_reading(path)
    except ValueError as exc:
        return done(2, f"blocked: {exc}")
    if args.top < 1:
        return done(2, f"blocked: --top must be 1 or more (got {args.top})")
    lessons = lessons or {}
    bad = bad or []
    mine = [e for e in lessons.values() if e["skill"] == args.skill]
    ranked = sorted(mine, key=lambda e: e["id"])
    ranked.sort(key=lambda e: e["last"], reverse=True)
    ranked.sort(key=lambda e: e["count"], reverse=True)  # most seen first, then most recent, then oldest id
    top = ranked[: args.top]
    by_kind = {}
    for e in mine:
        by_kind[e["kind"]] = by_kind.get(e["kind"], 0) + e["count"]
    data = {
        "skill": args.skill,
        "file": str(path),
        "made": datetime.date.today().isoformat(),
        "lessons": len(mine),
        "times_seen": sum(e["count"] for e in mine),
        "by_kind": dict(sorted(by_kind.items())),
        "unreadable_lines": [n for n, _ in bad],
        "top": [{k: e[k] for k in ("id", "kind", "count", "first", "last", "what", "why", "evidence")} for e in top],
    }
    print(f"skill: {args.skill}  file: {path}")
    print(f"lessons: {data['lessons']}, seen {data['times_seen']} time(s); by kind: "
          + (", ".join(f"{k} {v}" for k, v in data["by_kind"].items()) or "none"))
    for rank, e in enumerate(top, start=1):
        print(f"{rank}. {e['id']} [{e['kind']}] x{e['count']} last {e['last']}: {e['what']}")
        print(f"   why: {e['why']}")
        for ev in e["evidence"][-3:]:
            print(f"   evidence: {ev}")
    report_bad(bad)
    if args.json:
        pathlib.Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        with open(args.json, "x", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        print(f"wrote {args.json}")
    if bad:
        return done(2, f"RESULT not verified: {len(bad)} line(s) could not be read; the summary may miss lessons")
    if not mine:
        return done(0, f"RESULT pass: no lessons recorded for {args.skill}")
    return done(0, f"RESULT pass: {len(mine)} lesson(s) for {args.skill}, top {len(top)} shown")


def cmd_check(args):
    path = pathlib.Path(args.file)
    if not path.exists():
        return done(2, f"RESULT not verified: no file at {path} to check")
    if not path.is_file():
        return done(2, f"blocked: {path} is not a file")
    lessons, bad, count = read(path)
    root = inside_plugin(path)
    if root:
        print(f"warning: {path} is inside a plugin folder ({root}); lessons belong in the user's project")
    for number, problems in bad:
        print(f"line {number}: {'; '.join(problems)}")
    if bad:
        first = bad[0][0]
        return done(1, f"RESULT fail: {len(bad)} bad line(s), first at line {first}")
    print(f"{count} line(s), {len(lessons)} lesson(s), {sum(e['count'] for e in lessons.values())} time(s) seen")
    return done(0, f"RESULT pass: every line in {path} is valid")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    default = str(pathlib.Path(".mstack") / "lessons.jsonl")

    add = sub.add_parser("add", help="append one lesson")
    add.add_argument("--file", default=default, help=f"lessons file (default {default})")
    add.add_argument("--skill", required=True, help="the mstack skill the lesson is about")
    add.add_argument("--kind", required=True, choices=KINDS)
    add.add_argument("--what", required=True, help="what went wrong, one sentence, in the user's words")
    add.add_argument("--why", required=True, help="why it went wrong, one sentence")
    add.add_argument("--evidence", help="file:line, test case name or run id")
    add.add_argument("--date", help="YYYY-MM-DD, default today")
    add.set_defaults(run=cmd_add)

    lst = sub.add_parser("list", help="lessons grouped by skill and kind")
    lst.add_argument("--file", default=default)
    lst.add_argument("--skill")
    lst.add_argument("--kind", choices=KINDS)
    lst.set_defaults(run=cmd_list)

    summ = sub.add_parser("summary", help="top recurring lessons for one skill")
    summ.add_argument("--file", default=default)
    summ.add_argument("--skill", required=True)
    summ.add_argument("--top", type=int, default=TOP, help=f"how many lessons to show (default {TOP})")
    summ.add_argument("--json", help="also write the summary as JSON to this NEW file")
    summ.set_defaults(run=cmd_summary)

    chk = sub.add_parser("check", help="validate every line")
    chk.add_argument("--file", default=default)
    chk.set_defaults(run=cmd_check)

    args = parser.parse_args()
    try:
        return args.run(args)
    except UnicodeDecodeError:
        return done(2, f"blocked: {args.file} is not UTF-8 text")
    except OSError as exc:
        return done(2, f"blocked: {exc}")


if __name__ == "__main__":
    sys.exit(main())
