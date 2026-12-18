#!/usr/bin/env python3
"""Find work a user repeats that no installed skill covers, and start a new mstack skill for it.

  forge.py scan <folder of transcripts> --map skills.json [--min 3] [--min-sessions 2] [--since 2026-11-01]
  forge.py scaffold <name> --pack <pack> --into packs/<pack>/skills/<name>
  forge.py check <skill folder> [--repo <mstack root>]

scan (read-only)
  Reads Claude Code session transcripts (*.jsonl, searched below the folder). Only the user's own typed
  messages count: tool results, slash commands, system text, side-chain (subagent) prompts and one-word
  replies are skipped. Each message is redacted first (keys, tokens, passwords, emails, URLs and paths under
  a home folder become <secret>, <email>, <url>, <home-path>), then cut to a short phrase of at most 12 words.
  Whole messages are never printed. Requests are grouped by shared words (standard library only, no model),
  and a group whose core words are mostly found in an existing skill's description (its "Not for" part
  excluded) is left out as covered and named. Groups asked at least --min times in at least --min-sessions
  sessions are printed as candidates with counts, core words and up to three example phrases.

scaffold (writes new files only)
  Writes a skeleton skill that follows standard/SKILL-TEMPLATE.md into --into, which must not exist and must
  sit in a folder called skills/ inside a pack folder named --pack:
    <into>/SKILL.md                      to-do markers in every section
    <into>/scripts/<name_with_underscores>.py   a stub that ends blocked until it is written
    <pack>/tests/<name>.json             empty fire, quiet and tasks lists to fill in
  It refuses when the skill folder or the tests file already exists, and writes nothing then.

check
  Runs the repository's own validator (tools/validate.py --strict, found by walking up from the skill folder,
  or --repo) and keeps the lines about this skill, plus two checks of its own: no to-do markers left in
  SKILL.md, the scripts or the tests file, and each script answers --help.

End states (the last line printed):
  RESULT pass               scan: ran over readable requests (no candidates is a pass, nothing to do);
                            scaffold: files written; check: validator ok and no to-do marker left
  RESULT fail: ...          check: the validator or a forge check found a problem (listed)
  RESULT not verified: ...  scan: no user requests found, or too many unreadable lines;
                            check: the validator ran but did not report this skill
  blocked: ...              a missing folder or map, bad arguments, a folder or file that already exists,
                            no tools/validate.py
Exit codes: 0 pass, 1 fail, 2 not verified or blocked.

No network. scan and check never write. scaffold never overwrites.
"""
import argparse
import datetime
import json
import math
import pathlib
import re
import subprocess
import sys

DEFAULTS = pathlib.Path(__file__).resolve().parent.parent / "references" / "defaults.json"
MARK = "TO" + "DO"  # spelled in two parts so this file holds no to-do marker itself
NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+){0,2}$")

STOP = set("""
a an the and or but if of to in on at for with from by as is are was were be been being it its this that these those
there here then than so too very just also only even still now again please pls plz can could would should will shall
may might must do does did done doing have has had having i me my mine we us our you your yours he she they them their
what which who whom whose when where why how all any some each every no not yes ok okay hey hi hello thanks thank
let lets let's want wanted need needs needed like get got make made use using used go going one two thing things stuff
into out up down over about after before again more most less much many way also via per sure right well
""".split())

REDACTIONS = [
    (re.compile(r"(?:/Users|/home)/[^\s/'\"`]+(?:/[^\s'\"`),;]*)?"), "<home-path>"),
    (re.compile(r"(?<![\w/])~/[^\s'\"`),;]*"), "<home-path>"),
    (re.compile(r"(?i)\b[A-Za-z]:\\Users\\[^\s'\"`]*"), "<home-path>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<email>"),
    (re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://\S+"), "<url>"),
    (re.compile(r"(?i)\bwww\.\S+"), "<url>"),
    (re.compile(r"(?i)\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/\S*"), "<url>"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_.-]+"), "<secret>"),
    (re.compile(r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{8,}"), "<secret>"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{12,}"), "<secret>"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{8,}"), "<secret>"),
    (re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA)[0-9A-Z]{12,}\b"), "<secret>"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"), "<secret>"),
    (re.compile(r"\bhf_[A-Za-z0-9]{20,}"), "<secret>"),
    (re.compile(r"\bxapp-[A-Za-z0-9-]{8,}"), "<secret>"),
    (re.compile(r"(?i)\b(key|token|secret|password|passwd|pwd|pw|pass|bearer)(\s*[:=]\s*)(?!<)\S+"), r"\1\2<secret>"),
    (re.compile(r"(?i)\b(password|passwd|pwd|bearer)(\s+(?:is\s+)?)(?!<)\S+"), r"\1\2<secret>"),
    (re.compile(r"(?i)\b(key|token|secret)(\s+(?:is\s+)?)(?=\S*\d)(?!<)\S{8,}"), r"\1\2<secret>"),
    (re.compile(r"\b(?=[A-Za-z0-9_\-+/]*\d)(?=[A-Za-z0-9_\-+/]*[A-Za-z])[A-Za-z0-9_\-+/]{24,}={0,2}"), "<secret>"),
]
PLACEHOLDER = re.compile(r"<(?:secret|email|url|home-path)>")


def blocked(text):
    print(f"blocked: {text}")
    return 2


def load_defaults():
    data = json.loads(DEFAULTS.read_text(encoding="utf-8"))
    return {k: v["value"] for k, v in data.items() if isinstance(v, dict) and "value" in v}


def redact(text):
    for pattern, repl in REDACTIONS:
        text = pattern.sub(repl, text)
    return text


def stem(word):
    for suffix, repl in (("ies", "y"), ("ing", ""), ("ed", ""), ("s", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: len(word) - len(suffix)] + repl
    return word


def tokens(text, limit=None):
    text = PLACEHOLDER.sub(" ", text.lower())
    words = re.findall(r"[a-z][a-z0-9]+", text)
    if limit:
        words = words[:limit]
    return {stem(w) for w in words if w not in STOP and len(w) > 2}


def phrase(text, words):
    first = text.strip().splitlines()[0] if text.strip() else ""
    parts = re.sub(r"[^\w<>\-.,?' ]+", " ", first.lower()).split()
    parts = [p[:30] for p in parts[:words]]
    return " ".join(parts)


def user_texts(entry):
    """The user's own typed text in one transcript line, or None."""
    if not isinstance(entry, dict) or entry.get("type") != "user":
        return None
    if entry.get("isMeta") or entry.get("isSidechain") or entry.get("toolUseResult") is not None:
        return None
    msg = entry.get("message")
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return None
    content = msg.get("content")
    if isinstance(content, str):
        parts = [content]
    elif isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    else:
        return None
    text = "\n".join(p for p in parts if isinstance(p, str)).strip()
    if not text or text.startswith(("<", "[Request interrupted", "Caveat:")):
        return None
    return text


def load_map(path):
    """Skill name -> description text without its 'Not for' part."""
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("skills", data) if isinstance(data, dict) else data
    out = {}
    if isinstance(items, dict):
        items = [{"name": k, "description": v} for k, v in items.items()]
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and item.get("name") and isinstance(item.get("description"), str):
            desc = re.split(r"\bNot for\b", item["description"], maxsplit=1)[0]
            out[item["name"]] = tokens(desc)
    return out


def group(requests, join):
    clusters = []
    for req in requests:
        best, best_score = None, 0.0
        for c in clusters:
            core = c["core"]
            shared = len(req["tokens"] & core)
            if shared < 2:
                continue
            score = shared / min(len(req["tokens"]), len(core))
            if score >= join and score > best_score:
                best, best_score = c, score
        if best is None:
            best = {"members": [], "counts": {}, "core": set()}
            clusters.append(best)
        best["members"].append(req)
        for t in req["tokens"]:
            best["counts"][t] = best["counts"].get(t, 0) + 1
        need = max(1, math.ceil(len(best["members"]) / 2))
        best["core"] = {t for t, n in best["counts"].items() if n >= need}
    return clusters


def cmd_scan(args, d):
    folder, map_path = pathlib.Path(args.folder), pathlib.Path(args.map)
    if not folder.is_dir():
        return blocked(f"{folder} is not a folder of transcripts")
    if not map_path.is_file():
        return blocked(f"skill map {map_path} not found; give the mstack skills.json with --map")
    try:
        skills = load_map(map_path)
    except (ValueError, OSError) as exc:
        return blocked(f"skill map {map_path} could not be read: {exc}")
    if not skills:
        return blocked(f"skill map {map_path} has no skills with a name and description")
    since = None
    if args.since:
        try:
            since = datetime.date.fromisoformat(args.since)
        except ValueError:
            return blocked(f"--since '{args.since}' is not a date like 2026-11-01")
    files = sorted(folder.rglob("*.jsonl"))
    if not files:
        return blocked(f"no *.jsonl transcripts under {folder}")
    min_req = args.min if args.min is not None else d["min_requests"]
    min_ses = args.min_sessions if args.min_sessions is not None else d["min_sessions"]
    join, covered_at = d["join"], args.covered if args.covered is not None else d["covered"]

    lines = bad = skipped = old = dupes = 0
    seen, requests = set(), []
    for f in files:
        mdate = datetime.date.fromtimestamp(f.stat().st_mtime)
        with f.open(encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                if not raw.strip():
                    continue
                lines += 1
                try:
                    entry = json.loads(raw)
                except ValueError:
                    bad += 1
                    continue
                text = user_texts(entry)
                if text is None:
                    continue
                uid = entry.get("uuid")
                if uid:
                    if uid in seen:
                        dupes += 1
                        continue
                    seen.add(uid)
                stamp = str(entry.get("timestamp", ""))[:10]
                try:
                    day = datetime.date.fromisoformat(stamp)
                except ValueError:
                    day = mdate
                if since and day < since:
                    old += 1
                    continue
                clean = redact(text)
                toks = tokens(clean, d["token_words"])
                if len(toks) < 2:
                    skipped += 1
                    continue
                session = str(entry.get("sessionId") or f.stem)
                if not uid:
                    if (session, clean) in seen:
                        dupes += 1
                        continue
                    seen.add((session, clean))
                requests.append({"tokens": toks, "phrase": phrase(clean, d["phrase_words"]),
                                 "session": session, "day": day.isoformat()})

    print(f"skill-forge scan: {len(files)} transcript file(s), {lines} line(s)")
    print(f"  requests read: {len(requests)}; short replies skipped: {skipped}; repeated copies skipped: {dupes}; "
          f"unreadable lines: {bad}"
          + (f"; before --since {since}: {old}" if since else ""))
    print(f"  skill map: {len(skills)} skills from {map_path.name}")
    print(f"  settings: at least {min_req} requests in {min_ses} sessions; join {join}; covered at {covered_at}"
          " (mstack settings, references/defaults.json)")
    print("  privacy: only phrases of at most "
          f"{d['phrase_words']} words are shown, after keys, emails, URLs and home paths are redacted")
    if not requests:
        print("RESULT not verified: no user requests found in the transcripts (wrong folder, or all before --since)")
        return 2
    if lines and bad / lines > d["max_unreadable"]:
        print(f"RESULT not verified: {bad} of {lines} lines are not JSON; are these Claude Code transcripts?")
        return 2

    requests.sort(key=lambda r: (r["day"], r["session"]))
    candidates, covered = [], []
    for c in group(requests, join):
        sessions = {m["session"] for m in c["members"]}
        if len(c["members"]) < min_req or len(sessions) < min_ses:
            continue
        core = c["core"]
        best, share = None, 0.0
        for name, desc in skills.items():
            hit = len(core & desc)
            s = hit / len(core) if core else 0.0
            if hit >= 2 and s > share:
                best, share = name, s
        words = sorted(core, key=lambda t: (-c["counts"][t], t))[:6]
        row = {"n": len(c["members"]), "sessions": len(sessions), "words": words, "skill": best, "share": share,
               "examples": list(dict.fromkeys(m["phrase"] for m in c["members"]))[:3],
               "days": (c["members"][0]["day"], c["members"][-1]["day"])}
        (covered if best and share >= covered_at else candidates).append(row)
    candidates.sort(key=lambda r: (-r["n"], -r["sessions"]))

    print(f"\ncandidates (repeated, no skill covers them): {len(candidates)}")
    for i, r in enumerate(candidates, 1):
        near = f"; nearest skill {r['skill']} ({r['share']:.0%} of words)" if r["skill"] else ""
        print(f"  {i}. {r['n']} requests in {r['sessions']} sessions, {r['days'][0]} to {r['days'][1]}{near}")
        print(f"     core words: {', '.join(r['words'])}")
        for e in r["examples"]:
            print(f"     e.g. \"{e}\"")
    print(f"covered by an existing skill (left out): {len(covered)}")
    for r in covered:
        print(f"  - {r['n']} requests ({', '.join(r['words'])}) -> {r['skill']} ({r['share']:.0%} of words)")
    if not candidates:
        print("RESULT pass: no repeated task without a skill; nothing to do")
    else:
        print(f"RESULT pass: {len(candidates)} candidate task(s) for a new skill")
    return 0


SKILL_STUB = """---
name: {name}
description: {mark} <result the user gets>. Use when <situations in the user's words>. Not for <nearest other job> (use <that skill>).
license: MIT
metadata:
  pack: {pack}
  version: 0.1.0
  needs: python3
---

# {title}

{mark}: one sentence on what this skill produces.

## Done when

- `scripts/{script}` ran and its output, not a result typed by the model, is what the reply quotes.
- {mark}: another check a script or a person can run.

End in exactly one state: **pass**, **fail**, **not verified** (say which check could not run), or **blocked** (say what is needed from the user).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| {mark} | `{mark}` | {mark}; end as blocked |

## Steps

1. **Check needs.** Run the checks above.
2. **Run it.**
   ```
   python3 scripts/{script} {mark}
   ```
3. **{mark}.**
4. **Report.** State the end state first, then what was checked, what failed, and what was not verified.

## Rules

- {mark}: a judgement rule specific to this job.
- Never overwrite the user's input.

## Not for

- {mark}: a nearby request -> use `{mark}`.

## Level

- beginner: {mark}.
- standard: as written.
- expert: {mark}. No check is skipped at any level.
"""

SCRIPT_STUB = '''#!/usr/bin/env python3
"""{mark}: what {name} checks, every command and argument.

End states (the last line printed):
  RESULT pass / RESULT fail: ... / RESULT not verified: ... / blocked: ...
Exit codes: 0 pass, 1 fail, 2 not verified or blocked.
"""
import argparse
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args()
    # {mark}: write the check. Until then this script ends blocked.
    print("blocked: {name} is a scaffold; its check is not written yet ({mark})")
    return 2


if __name__ == "__main__":
    sys.exit(main())
'''


def cmd_scaffold(args):
    name, pack = args.name, args.pack
    if not NAME.match(name):
        return blocked(f"name '{name}' must be lower case, at most three words joined by hyphens")
    if not NAME.match(pack):
        return blocked(f"pack '{pack}' must be lower case words joined by hyphens")
    into = pathlib.Path(args.into)
    if into.exists() or into.is_symlink():
        return blocked(f"{into} already exists; scaffold writes into a new folder only")
    if into.name != name:
        return blocked(f"--into must end in the skill name '{name}' (got '{into.name}')")
    real = into.parent.resolve() / name
    if (into.parent.name != "skills" or into.parent.parent.name != pack or real.parent.name != "skills"
            or real.parent.parent.name != pack or real.parent.parent.parent.name != "packs"):
        return blocked(f"--into must be <repo>/packs/{pack}/skills/{name}")
    into = real
    pack_dir = into.parent.parent
    if not (pack_dir / ".claude-plugin" / "plugin.json").is_file():
        return blocked(f"{pack_dir} has no .claude-plugin/plugin.json; create the pack first")
    tests = pack_dir / "tests" / f"{name}.json"
    if tests.exists() or tests.is_symlink():
        return blocked(f"{tests} already exists; nothing written")
    script = name.replace("-", "_") + ".py"
    title = name.replace("-", " ").capitalize()
    (into / "scripts").mkdir(parents=True)
    (into / "references").mkdir()
    (into / "SKILL.md").write_text(SKILL_STUB.format(name=name, pack=pack, title=title, script=script, mark=MARK), encoding="utf-8")
    (into / "scripts" / script).write_text(SCRIPT_STUB.format(name=name, mark=MARK), encoding="utf-8")
    tests.parent.mkdir(exist_ok=True)
    stub = {"_todo": f"{MARK}: 10 fire, 10 quiet (5+ near misses naming the neighbour skill), 2+ tasks with fixtures; see standard/TESTS.md",
            "fire": [], "quiet": [], "tasks": []}
    with tests.open("x", encoding="utf-8") as fh:
        fh.write(json.dumps(stub, indent=2) + "\n")
    for p in (into / "SKILL.md", into / "scripts" / script, tests):
        print(f"wrote {p}")
    print("next: replace every to-do marker, write the script and a case script in tests/scripts/, then run check")
    print(f"RESULT pass: scaffold for {pack}/{name} written")
    return 0


def find_repo(start):
    for p in [start, *start.parents]:
        if (p / "tools" / "validate.py").is_file() and (p / "packs").is_dir():
            return p
    return None


def cmd_check(args):
    folder = pathlib.Path(args.folder).resolve()
    if not (folder / "SKILL.md").is_file():
        return blocked(f"{folder} has no SKILL.md")
    repo = pathlib.Path(args.repo).resolve() if args.repo else find_repo(folder)
    if repo is None or not (repo / "tools" / "validate.py").is_file():
        return blocked("no tools/validate.py found above the skill folder; give the mstack root with --repo")
    pack, name = folder.parent.parent.name, folder.name
    label = f"{pack}/{name}"
    proc = subprocess.run([sys.executable, "-B", str(repo / "tools" / "validate.py"), "--strict", "--root", str(repo)],
                          capture_output=True, text=True, timeout=300)
    mine = [ln for ln in proc.stdout.splitlines()
            if re.search(rf"\b{re.escape(label)}\b(?![\w-])", ln)]
    problems = [ln.strip() for ln in mine if ln.startswith(("FAIL", "warn"))]
    ok = any(ln.startswith("ok") for ln in mine)
    print(f"skill-forge check: {label} with {repo / 'tools' / 'validate.py'} --strict")
    for ln in mine:
        print(f"  validator: {ln.strip()}")

    todo = []
    tests = folder.parent.parent / "tests" / f"{name}.json"
    for p in [folder / "SKILL.md", *sorted((folder / "scripts").glob("*.py")), tests]:
        if p.is_file():
            for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if MARK in line:
                    todo.append(f"{p.name}:{i}")
    if todo:
        problems.append(f"to-do markers left: {', '.join(todo[:8])}" + (" ..." if len(todo) > 8 else ""))
    for script in sorted((folder / "scripts").glob("*.py")):
        try:
            h = subprocess.run([sys.executable, "-B", str(script), "--help"], capture_output=True, text=True, timeout=60)
            if h.returncode != 0:
                problems.append(f"{script.name} --help exited {h.returncode}")
            elif "Exit codes" not in h.stdout:
                problems.append(f"{script.name} --help does not state its exit codes")
        except subprocess.TimeoutExpired:
            problems.append(f"{script.name} --help did not finish in 60 s")
    for p in problems:
        print(f"  problem: {p}")
    if problems:
        print(f"RESULT fail: {len(problems)} problem(s) in {label}")
        return 1
    if not ok:
        print(f"RESULT not verified: the validator did not report {label}; is the folder at packs/<pack>/skills/<name>?")
        return 2
    print(f"RESULT pass: {label} passes the validator with no to-do marker left")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="find repeated requests no skill covers (read-only)")
    s.add_argument("folder", help="folder with Claude Code transcripts (*.jsonl), searched recursively")
    s.add_argument("--map", required=True, help="mstack skills.json (or a list of {name, description})")
    s.add_argument("--min", type=int, help="fewest requests for a candidate (default in references/defaults.json)")
    s.add_argument("--min-sessions", type=int, help="fewest sessions for a candidate")
    s.add_argument("--covered", type=float, help="share of core words in a description that counts as covered")
    s.add_argument("--since", help="only requests on or after this date (YYYY-MM-DD)")
    c = sub.add_parser("scaffold", help="write a skeleton skill into a new folder")
    c.add_argument("name")
    c.add_argument("--pack", required=True)
    c.add_argument("--into", required=True, help="new folder: <repo>/packs/<pack>/skills/<name>")
    k = sub.add_parser("check", help="run the repository validator on one skill")
    k.add_argument("folder")
    k.add_argument("--repo", help="mstack repository root (default: found above the skill folder)")
    args = parser.parse_args()
    try:
        if args.cmd == "scan":
            return cmd_scan(args, load_defaults())
        if args.cmd == "scaffold":
            return cmd_scaffold(args)
        return cmd_check(args)
    except OSError as exc:
        return blocked(f"could not read or write a file: {exc}")


if __name__ == "__main__":
    sys.exit(main())
