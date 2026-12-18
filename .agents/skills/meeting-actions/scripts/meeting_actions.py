#!/usr/bin/env python3
"""Pull action items out of Markdown meeting notes and check each has an owner and a due date. Read-only.

  meeting_actions.py notes/                         a folder of .md files, one meeting per file
  meeting_actions.py 2026-12-01.md 2026-12-08.md    some files
  meeting_actions.py running-notes.md               one file with a dated heading per meeting (## 2026-12-01)
  meeting_actions.py notes/ --as-of 2026-12-10 --repeat-limit 3 --out .mstack/actions.csv

What counts as an action item:
  - a task box:                  - [ ] Send the deck @dana due 2026-12-12      (- [x] is done)
  - a labelled line:             Action: ... / Action item: ... / TODO: ... / AI: ... (upper case AI only)
  - any bullet under a heading such as "Action items", "Next steps", "Follow-ups" (references/patterns.json)

What it reads from an item:
  owner    @handle, "owner: Name", "assigned to Name", or a line starting "Name to <verb>" (Dana to send ...)
  due      "due 2026-12-12", "due: 2026-12-12", "by 2026-12-12", "deadline 2026-12-12" or a calendar emoji;
           dates are YYYY-MM-DD. A due word that is not a date ("by Friday", "due ASAP") counts as no due date.
  done     [x], whole-line ~~strikethrough~~, (done), [done], status: done, DONE: at the start, a check-mark emoji
  meeting  date from front matter "date:", a "Date:" line, the first heading, or the file name, in that order

What it checks, on the latest copy of each open item:
  owner        present                                                     (fail when missing)
  due date     present and a calendar date                                 (fail when missing or vague)
  overdue      due date before --as-of (default: today, printed)           (fail)
  repeated     the same item, open, in several meetings: listed with the count; open in --repeat-limit
               meetings or more fails, in 2 it is a warning. Items are matched on their text without owner,
               due date and status words (references/patterns.json, "similarity").
Done items are counted and close every earlier copy of the same item; they are not checked for owner or date.
Not verified: a due date that is not a real day (2026-02-30), a meeting with no date (its items are not
ordered for the repeat count). Blocked: no path, no .md files. No action items found is not verified: the
patterns may not fit these notes.

--out writes a CSV of every item to a NEW file; it refuses to overwrite. The notes are never changed.

Exit codes: 0 = pass, 1 = fail, 2 = not verified or blocked. The last line printed is the result.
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
PATTERNS_FILE = HERE.parent / "references" / "patterns.json"

ISO = r"\d{4}-\d{2}-\d{2}"
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
BOX_RE = re.compile(r"^\s*[-*+]\s+\[( |x|X)\]\s+(.*)$")
LABEL_RE = re.compile(r"^\s*(?:[-*+]\s+)?(?:\*\*|__)?(?:action items?|action|todo|to do)(?:\*\*|__)?\s*[:\-]\s*(?:\*\*|__)?\s*(.+)$",
                      re.I)
AI_RE = re.compile(r"^\s*(?:[-*+]\s+)?(?:\*\*)?AI(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.+)$")
BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
OWNER_RES = [
    re.compile(r"(?<![\w.])@([A-Za-z][\w.\-]*[A-Za-z0-9])"),
    re.compile(r"\bowner\s*[:=]\s*([A-Z][\w.\-]*(?: [A-Z][\w.\-]*)?)", re.I),
    re.compile(r"\bassigned to\s+([A-Z][\w.\-]*(?: [A-Z][\w.\-]*)?)"),
    re.compile(r"^(?:\*\*)?([A-Z][a-z]+(?: [A-Z][a-z]+)?)(?:\*\*)?\s+(?:to|will)\s+[a-z]"),
]
DUE_KEY = r"(?:\bdue(?:\s+(?:date|on|by))?|\bby|\bdeadline|\U0001F4C5|\U0001F5D3️?)"
DUE_DATE_RE = re.compile(DUE_KEY + r"\s*[:=]?\s*(" + ISO + r")", re.I)
DUE_ANY_RE = re.compile(DUE_KEY + r"\s*[:=]?\s*([^,;()\[\]]{1,30})", re.I)
CHECK_EMOJI = ("✅", "✔")


def load_patterns():
    data = json.loads(PATTERNS_FILE.read_text(encoding="utf-8"))
    return {k: v["value"] for k, v in data.items()}


def parse_day(text):
    """A date from YYYY-MM-DD text: (date, None), (None, 'unreadable') or (None, None) if no date."""
    m = DATE_RE.search(text or "")
    if not m:
        return None, None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), None
    except ValueError:
        return None, "unreadable"


def meeting_date(lines, name):
    """Date of a meeting from front matter, a Date: line, the first heading or the file name."""
    if lines and lines[0].strip() == "---":
        for ln in lines[1:]:
            if ln.strip() == "---":
                break
            m = re.match(r"\s*date\s*:\s*(.*)", ln, re.I)
            if m:
                return parse_day(m.group(1))[0], "front matter"
    for ln in lines[:40]:
        m = re.match(r"^\s*(?:[-*]\s+)?(?:\*\*|__)?date(?:\*\*|__)?\s*:\s*(?:\*\*|__)?\s*(.*)", ln, re.I)
        if m:
            d = parse_day(m.group(1))[0]
            if d:
                return d, "Date: line"
    for ln in lines:
        if HEADING_RE.match(ln):
            d = parse_day(ln)[0]
            if d:
                return d, "heading"
            break
    d = parse_day(name)[0]
    return (d, "file name") if d else (None, None)


def split_meetings(path, text):
    """One meeting per file, or one per dated heading when a file holds two or more."""
    lines = text.splitlines()
    dated = [i for i, ln in enumerate(lines) if HEADING_RE.match(ln) and parse_day(ln)[0]]
    if len(dated) < 2:
        d, how = meeting_date(lines, path.name)
        return [{"label": str(path), "date": d, "how": how, "lines": list(enumerate(lines, 1))}]
    out = []
    for n, start in enumerate(dated):
        end = dated[n + 1] if n + 1 < len(dated) else len(lines)
        d = parse_day(lines[start])[0]
        out.append({"label": f"{path} ({d})", "date": d, "how": "heading",
                    "lines": [(i + 1, lines[i]) for i in range(start, end)]})
    return out


def is_done(raw, box, words):
    s = raw.strip()
    if box in ("x", "X"):
        return True
    if re.fullmatch(r"~~.+~~", s):
        return True
    if any(e in s for e in CHECK_EMOJI):
        return True
    alt = "|".join(re.escape(w) for w in words)
    if re.search(r"[(\[]\s*(?:" + alt + r")\s*[)\]]", s, re.I):
        return True
    if re.search(r"\bstatus\s*[:=]\s*(?:" + alt + r")\b", s, re.I):
        return True
    if re.match(r"^(?:\*\*)?(?:" + alt + r")(?:\*\*)?\s*(?::|-(?=\s))", s, re.I):
        return True
    return False


NOT_NAMES = {"need", "needs", "try", "remember", "plan", "want", "have", "going", "how", "what", "who", "also",
             "team", "we", "they", "someone", "somebody", "nobody", "everyone", "agreed", "decided", "time", "next",
             # imperative verbs that take "to": "Send to finance", "Talk to legal" name no owner
             "send", "talk", "speak", "write", "reply", "respond", "report", "move", "go", "return", "forward",
             "submit", "email", "mail", "post", "push", "deliver", "ship", "hand", "give", "show", "present",
             "explain", "escalate", "delegate", "assign", "invite", "introduce", "reach", "get", "come", "point",
             "add", "apply", "attach", "change", "convert", "compare", "commit", "transfer", "promote", "revert",
             "roll", "set", "switch", "migrate", "upgrade", "downgrade", "link", "connect", "listen", "refer",
             "pass", "upload", "export", "import", "publish", "circulate", "distribute", "share", "remind", "ask"}


def find_owner(text):
    for rx in OWNER_RES:
        m = rx.search(text)
        if m and m.group(1).strip().lower() not in NOT_NAMES:
            return m.group(1).strip()
    return None


def find_due(text, vague_words):
    """(date, None) | (None, 'unreadable: x') | (None, 'vague: x') | (None, None)."""
    m = DUE_DATE_RE.search(text)
    if m:
        d, err = parse_day(m.group(1))
        return (d, None) if d else (None, f"unreadable: {m.group(1)}")
    for m in DUE_ANY_RE.finditer(text):
        phrase = m.group(1).strip().rstrip(".").lower()
        for w in sorted(vague_words, key=len, reverse=True):
            if re.match(r"(?:the\s+)?" + re.escape(w) + r"\b", phrase):
                return None, f"vague: {m.group(1).strip()}"
        if re.match(r"\d{1,2}[/.]\d{1,2}(?:[/.]\d{2,4})?\b", phrase):
            return None, f"unreadable: {m.group(1).strip()}"
    return None, None


def key_text(text, owner):
    s = text.lower()
    s = re.sub(r"~~", "", s)
    s = re.sub(DUE_KEY + r"\s*[:=]?\s*[^,;()\[\]]{0,30}", " ", s, flags=re.I)
    s = re.sub(r"@[\w.\-]+", " ", s)
    s = re.sub(r"\b(?:owner\s*[:=]|assigned to)\s*\S+", " ", s)
    if owner:
        s = re.sub(r"^\W*" + re.escape(owner.lower()) + r"\s+(?:to|will)\s+", "", s)
    s = re.sub(r"[(\[]\s*\w+\s*[)\]]", " ", s)
    s = re.sub(r"\bstatus\s*[:=]\s*\w+", " ", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def extract(meeting, pat):
    heads = [h.lower() for h in pat["action_headings"]]
    items, under, level = [], False, 0
    for lineno, ln in meeting["lines"]:
        h = HEADING_RE.match(ln)
        if h:
            title = re.sub(r"[*_`:]", "", h.group(2)).strip().lower()
            if any(title == x or title.startswith(x + " ") or title.endswith(" " + x) for x in heads):
                under, level = True, len(h.group(1))
            elif under and len(h.group(1)) <= level:
                under = False
            continue
        box, body = None, None
        m = BOX_RE.match(ln)
        if m:
            box, body = m.group(1), m.group(2)
        else:
            m = LABEL_RE.match(ln) or AI_RE.match(ln)
            if m:
                body = m.group(1)
            elif under:
                m = BULLET_RE.match(ln)
                if m:
                    body = m.group(1)
        if not body or not body.strip():
            continue
        body = body.strip()
        owner = find_owner(re.sub(r"^~~|~~$", "", body))
        due, due_err = find_due(body, pat["vague_due"])
        items.append({"meeting": meeting, "line": lineno, "text": body, "owner": owner, "due": due,
                      "due_err": due_err, "done": is_done(body, box, pat["done_words"]),
                      "key": key_text(body, owner)})
    return items


def short(text, n=70):
    t = re.sub(r"\s+", " ", text).strip()
    return t if len(t) <= n else t[: n - 3] + "..."


def where(item):
    return f"{item['meeting']['label']}:{item['line']}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", type=pathlib.Path, help="Markdown files or folders of .md files")
    ap.add_argument("--as-of", help="date for overdue items, YYYY-MM-DD (default: today)")
    ap.add_argument("--repeat-limit", type=int, help="open in this many meetings or more fails (default from references)")
    ap.add_argument("--out", type=pathlib.Path, help="write every item to this NEW CSV file")
    args = ap.parse_args()
    pat = load_patterns()
    limit = args.repeat_limit or int(pat["repeat_fail_at"])
    sim = float(pat["similarity"])

    if args.as_of:
        as_of, err = parse_day(args.as_of)
        if not as_of or not re.fullmatch(ISO, args.as_of.strip()):
            print(f"--as-of {args.as_of!r} is not a YYYY-MM-DD date")
            print("blocked: give --as-of as YYYY-MM-DD")
            return 2
        as_of_note = "given"
    else:
        as_of, as_of_note = datetime.date.today(), "today, no --as-of given"

    files = []
    for p in args.paths:
        if not p.exists():
            print(f"{p} does not exist")
            print(f"blocked: {p} does not exist; give the meeting notes file or folder")
            return 2
        if p.is_dir():
            files += sorted(x for x in p.rglob("*") if x.is_file() and x.suffix.lower() in (".md", ".markdown"))
        else:
            files.append(p)
    if not files:
        print("blocked: no .md files found in " + ", ".join(str(p) for p in args.paths))
        return 2
    if args.out and args.out.exists():
        print(f"blocked: {args.out} exists; --out writes a new file and never overwrites")
        return 2

    meetings = []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError) as exc:
            print(f"NOT VERIFIED could not read {f}: {exc}")
            meetings.append({"label": str(f), "date": None, "how": None, "lines": [], "unread": True})
            continue
        meetings += split_meetings(f, text)

    fails, unverified, warns = [], [], []
    for m in meetings:
        if m.get("unread"):
            unverified.append(f"could not read {m['label']}")
        elif m["date"] is None:
            unverified.append(f"no meeting date in {m['label']}: its items are not ordered for the repeat count")
    items = []
    for m in meetings:
        items += extract(m, pat)

    print(f"meeting-actions: {len(meetings)} meeting(s) in {len(files)} file(s), as of {as_of} ({as_of_note})")
    for m in meetings:
        print(f"  {m['label']}: date {m['date'] or 'not found'}" + (f" (from {m['how']})" if m["how"] else ""))
    if not items:
        print("checked: no line matched an action-item pattern (task box, Action:/TODO:, bullets under an Action items heading)")
        print("RESULT not verified: no action items found; the notes may use another format, so say how actions are written")
        return 2

    # group copies of the same item across meetings, oldest meeting first
    dated = sorted((i for i in items if i["meeting"]["date"]), key=lambda i: (i["meeting"]["date"], i["line"]))
    undated = [i for i in items if not i["meeting"]["date"]]
    groups = []
    for it in dated:
        best = None
        for g in groups:
            last = g[-1]
            if last["meeting"] is it["meeting"] or not it["key"]:
                continue
            r = difflib.SequenceMatcher(None, last["key"], it["key"]).ratio()
            if r >= sim and (best is None or r > best[0]):
                best = (r, g)
        if best:
            best[1].append(it)
        else:
            groups.append([it])
    groups += [[i] for i in undated]

    latest = [g[-1] for g in groups]
    open_items = [i for i in latest if not i["done"]]
    done_n = len(latest) - len(open_items)
    print(f"checked: {len(items)} action item line(s), {len(latest)} distinct item(s): {len(open_items)} open, {done_n} done")
    print("checked on each open item: owner, due date (YYYY-MM-DD), overdue against the as-of date, repeats across meetings")

    no_owner, no_due, vague, overdue, repeated_fail, repeated_warn = [], [], [], [], [], []
    for it in open_items:
        label = f"{where(it)} \"{short(it['text'])}\""
        if not it["owner"]:
            no_owner.append(it)
            fails.append(f"no owner: {label}")
        if it["due_err"] and it["due_err"].startswith("unreadable"):
            unverified.append(f"due date not a real YYYY-MM-DD day ({it['due_err'][12:]}): {label}")
        elif it["due_err"] and it["due_err"].startswith("vague"):
            vague.append(it)
            fails.append(f"due date is not a date (\"{it['due_err'][7:]}\"): {label}")
        elif not it["due"]:
            no_due.append(it)
            fails.append(f"no due date: {label}")
        elif it["due"] < as_of:
            overdue.append(it)
            fails.append(f"overdue by {(as_of - it['due']).days} day(s) (due {it['due']}, owner "
                         f"{it['owner'] or 'none'}): {label}")
        if it["due"] and it["meeting"]["date"] and it["due"] < it["meeting"]["date"]:
            warns.append(f"due {it['due']} is before the meeting it was written in ({it['meeting']['date']}): {label}")
    for g in groups:
        if g[-1]["done"]:
            continue
        seen = sorted({str(i["meeting"]["date"]) for i in g})
        if len(seen) < 2:
            continue
        line = f"open in {len(seen)} meetings ({', '.join(seen)}): {where(g[-1])} \"{short(g[-1]['text'])}\""
        if len(seen) >= limit:
            repeated_fail.append(g)
            fails.append(line)
        else:
            repeated_warn.append(g)
            warns.append(line)

    print(f"  open without owner: {len(no_owner)}")
    print(f"  open without a due date: {len(no_due)}; with a due word that is not a date: {len(vague)}")
    print(f"  overdue on {as_of}: {len(overdue)}")
    print(f"  repeated and still open: {len(repeated_fail) + len(repeated_warn)} "
          f"({len(repeated_fail)} in {limit}+ meetings, {len(repeated_warn)} in fewer)")
    for f in fails:
        print("FAIL " + f)
    for u in unverified:
        print("NOT VERIFIED " + u)
    for w in warns:
        print("WARN " + w)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with open(args.out, "x", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["meeting", "meeting_date", "line", "item", "owner", "due", "status", "meetings_seen"])
            for g in groups:
                it = g[-1]
                w.writerow([it["meeting"]["label"], it["meeting"]["date"] or "", it["line"], it["text"],
                            it["owner"] or "", it["due"] or (it["due_err"] or ""), "done" if it["done"] else "open",
                            len({str(i["meeting"]["date"]) for i in g})])
        print(f"wrote {args.out} ({len(groups)} items)")

    if fails:
        parts = []
        for n, what in ((len(no_owner), "without owner"), (len(no_due) + len(vague), "without a due date"),
                        (len(overdue), "overdue"), (len(repeated_fail), f"open in {limit}+ meetings")):
            if n:
                parts.append(f"{n} {what}")
        print("RESULT fail: " + ", ".join(parts))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) or meeting(s) could not be checked (see NOT VERIFIED)")
        return 2
    print(f"RESULT pass: {len(open_items)} open item(s) all have an owner and a due date, none overdue on {as_of}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
