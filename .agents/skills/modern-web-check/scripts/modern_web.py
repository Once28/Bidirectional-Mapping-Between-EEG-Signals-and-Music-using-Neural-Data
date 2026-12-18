#!/usr/bin/env python3
"""Find outdated web platform patterns in HTML, CSS and JavaScript source files.

Reads the files under the paths given and checks them against references/rules.json. Each finding names
the file and line, what is wrong, what the platform offers now, and when keeping the old pattern is right.

Rule kinds:
  fix        a measurable problem (security, zoom blocked, blocked rendering). Fails the check.
  modernize  an older way to do what the platform now does natively. Listed; fails only with --strict.

To keep a finding on purpose, put a note on the same line or the line above:
  // mstack-keep: <rule-id> <reason>        (or /* ... */, <!-- ... -->, {/* ... */})
A note without a reason does not count.

Exit codes: 0 pass, 1 fail, 2 not verified (no web files found) or blocked (path missing, bad rules file).
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RULES = HERE.parent / "references" / "rules.json"

KINDS = {
    ".html": "html", ".htm": "html", ".vue": "html", ".svelte": "html", ".astro": "html",
    ".jsx": "jsx", ".tsx": "jsx",
    ".js": "js", ".mjs": "js", ".cjs": "js", ".ts": "js", ".mts": "js",
    ".css": "css", ".scss": "css", ".sass": "css", ".less": "css",
}
# Files that hold markup and script together are checked as both.
ALSO = {"html": {"js"}, "jsx": {"js", "html"}}
SKIP_DIRS = {"node_modules", ".git", "dist", "build", "out", ".next", ".nuxt", ".svelte-kit", "coverage",
             "vendor", "bower_components", ".mstack", "__pycache__", ".venv", "venv", ".turbo", ".cache"}
MAX_BYTES = 1_000_000
KEEP = re.compile(r"mstack-keep:\s*([a-z0-9-]+)(\s+[^\s*>}-][^\n]*)?")


def load_rules(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    rules = []
    for rule in data["rules"]:
        flags = 0
        for letter in rule.get("flags", ""):
            flags |= {"i": re.I, "s": re.S, "m": re.M}[letter]
        rule = dict(rule)
        rule["re"] = re.compile(rule["pattern"], flags)
        for key in ("unless_in_file", "requires_in_file", "unless_in_match"):
            if key in rule:
                rule[key + "_re"] = re.compile(rule[key], re.I | re.S)
        rules.append(rule)
    return data, rules


def walk(paths, exclude):
    seen = set()
    for start in paths:
        start = Path(start)
        items = [start] if start.is_file() else []
        if start.is_dir():
            for root, dirs, files in os.walk(start):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".") or d == ".well-known")
                items.extend(Path(root) / f for f in sorted(files))
        for item in items:
            kind = KINDS.get(item.suffix.lower())
            if not kind or ".min." in item.name or item in seen:
                continue
            if any(item.match(pattern) or pattern in item.as_posix() for pattern in exclude):
                continue
            seen.add(item)
            yield item, kind


def keep_note(lines, number, rule_id):
    """Return (kept, note) for a finding on 1-based line `number`."""
    for index in (number - 1, number - 2):
        if 0 <= index < len(lines):
            for match in KEEP.finditer(lines[index]):
                if match.group(1) == rule_id:
                    reason = (match.group(2) or "").strip().rstrip("*/->} ").strip()
                    return (True, reason) if reason else (False, "mstack-keep note has no reason")
    return False, None


def scan_file(path, kind, rules, only):
    try:
        if path.stat().st_size > MAX_BYTES:
            return [], f"{path}: larger than {MAX_BYTES} bytes, skipped"
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [], f"{path}: could not read ({exc})"
    kinds = {kind} | ALSO.get(kind, set())
    lines = text.splitlines()
    found = []
    for rule in rules:
        if only and rule["id"] not in only and rule["kind"] not in only:
            continue
        if not kinds & set(rule["files"]):
            continue
        if "unless_in_file_re" in rule and rule["unless_in_file_re"].search(text):
            continue
        if "requires_in_file_re" in rule and not rule["requires_in_file_re"].search(text):
            continue
        for match in rule["re"].finditer(text):
            if "unless_in_match_re" in rule and rule["unless_in_match_re"].search(match.group(0)):
                continue
            number = text.count("\n", 0, match.start()) + 1
            kept, note = keep_note(lines, number, rule["id"])
            snippet = " ".join(match.group(0).split())[:100]
            found.append({"file": str(path), "line": number, "rule": rule["id"], "kind": rule["kind"],
                          "match": snippet, "kept": kept, "note": note})
    return found, None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*", default=["."], help="files or folders to check (default: current folder)")
    parser.add_argument("--strict", action="store_true", help="modernize findings also fail the check")
    parser.add_argument("--only", action="append", default=[], help="only this rule id or kind (fix, modernize); repeatable")
    parser.add_argument("--exclude", action="append", default=[], help="skip paths containing this text or matching this glob; repeatable")
    parser.add_argument("--rules", default=str(RULES), help="rules file (default: references/rules.json)")
    parser.add_argument("--list-rules", action="store_true", help="print the rules and exit")
    parser.add_argument("--json", metavar="FILE", help="also write the findings to this JSON file")
    args = parser.parse_args(argv)

    try:
        data, rules = load_rules(Path(args.rules))
    except (OSError, ValueError, KeyError, re.error) as exc:
        print(f"blocked: could not read the rules file {args.rules}: {exc}")
        return 2
    if args.list_rules:
        print(f"rules checked {data.get('checked')} ({len(rules)}):")
        for rule in rules:
            print(f"  {rule['id']:<30} {rule['kind']:<10} {rule['problem']}")
        print(f"RESULT pass: {len(rules)} rules listed, nothing scanned")
        return 0
    known = {r["id"] for r in rules} | {"fix", "modernize"}
    unknown = [o for o in args.only if o not in known]
    if unknown:
        print(f"blocked: unknown --only value {', '.join(unknown)}. Run --list-rules to see the ids.")
        return 2
    missing = [p for p in args.paths if not Path(p).exists()]
    if missing:
        print(f"blocked: not found: {', '.join(missing)}")
        return 2

    files = list(walk(args.paths, args.exclude))
    print(f"checked: {len(files)} web source files under {', '.join(args.paths)} against {len(rules)} rules (dated {data.get('checked')})")
    if not files:
        print("RESULT not verified: no HTML, CSS or JavaScript source files found (node_modules, build output and .min files are skipped)")
        return 2

    findings, notes = [], []
    for path, kind in files:
        found, note = scan_file(path, kind, rules, set(args.only))
        findings.extend(found)
        if note:
            notes.append(note)

    by_id = {r["id"]: r for r in rules}
    open_items = [f for f in findings if not f["kept"]]
    kept = [f for f in findings if f["kept"]]
    groups = [("fix", "to fix"), ("modernize", "to modernize")]
    for kind, title in groups:
        items = [f for f in open_items if f["kind"] == kind]
        print(f"\n{title} ({len(items)})")
        for rule_id in sorted({f["rule"] for f in items}):
            rule = by_id[rule_id]
            hits = [f for f in items if f["rule"] == rule_id]
            print(f"  {rule_id}: {rule['problem']}")
            print(f"    use: {rule['use']}")
            print(f"    keep when: {rule['keep_when']}")
            for hit in hits:
                extra = f"  ({hit['note']})" if hit["note"] else ""
                print(f"    {hit['file']}:{hit['line']}  {hit['match']}{extra}")
    if kept:
        print(f"\nkept on purpose ({len(kept)})")
        for hit in kept:
            print(f"  {hit['file']}:{hit['line']}  {hit['rule']}: {hit['note']}")
    for note in notes:
        print(f"not checked: {note}")

    if args.json:
        Path(args.json).write_text(json.dumps({"rules_checked": data.get("checked"), "files": len(files),
                                               "findings": findings, "not_checked": notes}, indent=2), encoding="utf-8")
        print(f"\nfindings written to {args.json}")

    fixes = [f for f in open_items if f["kind"] == "fix"]
    modern = [f for f in open_items if f["kind"] == "modernize"]
    counts = f"{len(fixes)} to fix, {len(modern)} to modernize, {len(kept)} kept on purpose, {len(files)} files"
    if fixes or (args.strict and modern):
        print(f"\nRESULT fail: {counts}")
        return 1
    if notes:
        print(f"\nRESULT not verified: {counts}; {len(notes)} files could not be checked")
        return 2
    print(f"\nRESULT pass: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
