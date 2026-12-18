#!/usr/bin/env python3
"""Check job posts (.md or .txt) for a pay range where a listed jurisdiction expects one, required and
nice-to-have lists kept apart, a location and work-mode line, and words from an exclusionary word list. Read-only.

  job_post_check.py post.md                         one post
  job_post_check.py posts/                          every .md and .txt file in a folder
  job_post_check.py post.md --jurisdiction US-CO    the role is covered by this list entry whatever the location says
  job_post_check.py post.md --require-salary        a pay range is expected whatever the location
  job_post_check.py posts/ --places my-places.json --words my-words.json --out report.json

What it checks, per post:
  location    a line such as "Location: Denver, CO" with a value
  work mode   "Work mode: hybrid" (or Workplace, Work arrangement), or remote / hybrid / on-site in the location line
  lists       a required list (Requirements, Required, Minimum qualifications, What you need ...) with items,
              no required item that says "a plus", "nice to have", "preferred", "bonus" or "ideally";
              a nice-to-have list is reported when present (a post with none is fine)
  pay         when the location matches an entry in the places file (references/pay-transparency.json),
              or --jurisdiction / --require-salary is given: a range with a currency, lowest not above highest,
              on a line with a pay word (salary, pay, per year ...) or under a pay heading.
              A single figure or "competitive salary" fails. A range with no currency is not verified.
              A top more than wide_range_ratio times the bottom is a warning.
  words       each term in the word file (references/exclusionary-words.json): level "fail" fails, "warn" is listed.

The places file is an example list dated 2026-12-10 and not checked against the statutes. This is a text check,
not legal advice; a qualified person signs off on whether a post meets the law where it is published.

--out writes a JSON report to a NEW file and refuses to overwrite one. The posts are never changed.

Exit codes: 0 = pass, 1 = fail (a missing line, list problem, missing or wrong pay range, a fail-level word),
            2 = not verified (a range with no currency, no location so the pay rule cannot be judged)
                or blocked (no posts, unreadable files, a bad places or word file, an unknown --jurisdiction).
The last line printed is the result.
"""
import argparse
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
PLACES_FILE = HERE.parent / "references" / "pay-transparency.json"
WORDS_FILE = HERE.parent / "references" / "exclusionary-words.json"

LOCATION = re.compile(r"^\W*(locations?|based in|office location|job location)\W*:\W*(.*)$", re.I)
MODE_LINE = re.compile(r"^\W*(work ?mode|workplace(?: type)?|work arrangement|work model|remote policy)\W*:\W*(.*)$", re.I)
MODE_WORDS = re.compile(r"\b(remote|hybrid|on-?site|in[- ]office|office[- ]based|in person)\b", re.I)
HEADING_MD = re.compile(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$")
HEADING_BOLD = re.compile(r"^\s*(?:\*\*|__)(.+?)(?:\*\*|__)\s*:?\s*$")
HEADING_COLON = re.compile(r"^\s*([A-Za-z][A-Za-z '’/\-]{2,60}):\s*$")
BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+(.*\S)")
NICE = re.compile(r"\b(nice[- ]to[- ]haves?|preferred|bonus(?: points)?|desirable|desired|plus|extra credit|good to have)\b", re.I)
REQUIRED = re.compile(r"\b(requirements?|required|must[- ]haves?|what you(?:'ll|’ll| will)? need|minimum qualifications|"
                      r"basic qualifications|qualifications|you have|who you are)\b", re.I)
SOFT_IN_REQUIRED = re.compile(r"\b(a plus|nice to have|nice-to-have|preferred|bonus|ideally|is an advantage)\b", re.I)
CUR = r"(?:[$€£₹¥]|USD|EUR|GBP|INR|CAD|AUD|CHF|SGD|JPY|NZD)"
NUM = r"\d[\d,.]*\s?[kK]?"
RANGE = re.compile(rf"(?P<c1>{CUR})?\s?(?P<a>{NUM})\s*(?:-|–|—|to)\s*(?P<c2>{CUR})?\s?(?P<b>{NUM})(?:\s?(?P<c3>{CUR}))?")
SINGLE = re.compile(rf"{CUR}\s?{NUM}|{NUM}\s?{CUR}")
PAY_WORDS = re.compile(r"\b(salary|pay|compensation|base|wage|per hour|per year|per annum|annual|hourly|/\s?(?:yr|year|hr|hour))\b", re.I)
PAY_HEAD = re.compile(r"\b(pay|salary|salaries|compensation|wages?|remuneration|pay range)\b", re.I)
VAGUE_PAY = re.compile(r"\b(competitive (?:salary|pay|compensation)|doe|depending on experience|negotiable)\b", re.I)


def number(text):
    """'120,000' -> 120000, '120k' -> 120000, '60.000' -> 60000. ValueError when unreadable."""
    s = text.strip().replace(" ", "")
    mult = Decimal(1)
    if s[-1:] in "kK":
        mult, s = Decimal(1000), s[:-1]
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    s = s.replace(",", "")
    try:
        return Decimal(s) * mult
    except InvalidOperation:
        raise ValueError(text)


def load_json(path, what):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"blocked: cannot read the {what} file {path}: {exc}")


def load_places(path):
    data = load_json(path, "places")
    places = []
    for entry in data.get("jurisdictions", []):
        val = entry.get("value") or {}
        if not entry.get("id") or not val.get("match"):
            raise SystemExit(f"blocked: places file {path}: an entry has no id or no match terms")
        places.append({"id": entry["id"], "name": val.get("name", entry["id"]),
                       "match": [m.lower() for m in val["match"]], "verified": bool(entry.get("verified"))})
    ratio = Decimal(str(((data.get("settings") or {}).get("wide_range_ratio") or {}).get("value", "2")))
    return places, ratio


def load_words(path):
    data = load_json(path, "word")
    terms = []
    for t in data.get("terms", []):
        if not t.get("value") or t.get("level") not in ("fail", "warn"):
            raise SystemExit(f"blocked: word file {path}: each term needs a value and level fail or warn")
        pat = re.compile(r"(?<![\w-])" + r"\s+".join(re.escape(w) for w in t["value"].split()) + r"(?![\w-])", re.I)
        terms.append(dict(t, pattern=pat))
    return terms


def term_hits(term, place):
    pre = r"(?<![a-z])" if term[:1].isalnum() else ""
    post = r"(?![a-z])" if term[-1:].isalnum() else ""
    return re.search(pre + re.escape(term) + post, place) is not None


def sections(lines):
    """[(heading, kind, [(line_no, item)])]; kind is required, nice or other."""
    out, current = [], None
    for no, line in enumerate(lines, 1):
        m = HEADING_MD.match(line) or HEADING_BOLD.match(line) or HEADING_COLON.match(line)
        if m and not BULLET.match(line):
            title = m.group(1).strip()
            kind = "nice" if NICE.search(title) else "required" if REQUIRED.search(title) else "other"
            current = (title, kind, [])
            out.append(current)
            continue
        b = BULLET.match(line)
        if b and current is not None:
            current[2].append((no, b.group(1)))
    return out


def check_post(path, text, places, ratio, words, forced, require_salary):
    fails, nv, warns, notes = [], [], [], []
    lines = text.splitlines()

    loc = next(((no, m.group(2).strip()) for no, ln in enumerate(lines, 1) if (m := LOCATION.match(ln))), None)
    mode = next(((no, m.group(2).strip()) for no, ln in enumerate(lines, 1) if (m := MODE_LINE.match(ln))), None)
    if not loc or not loc[1]:
        fails.append("no location line (for example 'Location: Denver, CO')")
    else:
        notes.append(f"location line {loc[0]}: {loc[1]}")
    mode_text = (mode[1] if mode else "") + " " + (loc[1] if loc else "")
    if mode and not MODE_WORDS.search(mode[1]):
        fails.append(f"work mode line {mode[0]} does not say remote, hybrid or on-site: {mode[1]!r}")
    elif not MODE_WORDS.search(mode_text):
        fails.append("no work mode (remote, hybrid or on-site) on a work mode or location line")
    else:
        notes.append(f"work mode: {MODE_WORDS.search(mode_text).group(1).lower()}")

    secs = sections(lines)
    req = [s for s in secs if s[1] == "required"]
    nice = [s for s in secs if s[1] == "nice"]
    if not req:
        fails.append("no required list (a heading such as 'Requirements' or 'What you need' with bullet items)")
    else:
        items = [it for s in req for it in s[2]]
        if not items:
            fails.append(f"required list '{req[0][0]}' has no bullet items")
        for no, item in items:
            m = SOFT_IN_REQUIRED.search(item)
            if m:
                fails.append(f"line {no}: required item says '{m.group(1)}', so it belongs in a nice-to-have list: {item!r}")
        notes.append(f"required list: {len(items)} item(s)")
    if nice:
        notes.append(f"nice-to-have list: {sum(len(s[2]) for s in nice)} item(s)")
    else:
        notes.append("no nice-to-have list (fine if there are none)")

    # pay
    place = (loc[1] if loc else "").lower()
    covered = [p for p in places if any(term_hits(t, place) for t in p["match"])]
    if forced:
        covered = [forced] + [p for p in covered if p is not forced]
    ranges, bare, singles = [], [], []
    heading = ""
    for no, ln in enumerate(lines, 1):
        h = HEADING_MD.match(ln) or HEADING_BOLD.match(ln) or HEADING_COLON.match(ln)
        if h and not BULLET.match(ln):
            heading = h.group(1)
        # a figure range counts as pay only on a line with a pay word or under a pay heading,
        # so "we raised $10-20 million" does not satisfy the pay rule
        pay_context = bool(PAY_WORDS.search(ln) or PAY_HEAD.search(heading))
        for m in RANGE.finditer(ln):
            if not pay_context:
                continue
            if m.group("c1") or m.group("c2") or m.group("c3"):
                ranges.append((no, m))
            elif not re.match(r"\s*(?:\+\s*)?(?:years?|yrs?)\b", ln[m.end():], re.I):
                bare.append((no, m.group(0).strip()))
        if not RANGE.search(ln) and PAY_WORDS.search(ln) and SINGLE.search(ln):
            singles.append((no, SINGLE.search(ln).group(0)))
    vague = [(no, m.group(1)) for no, ln in enumerate(lines, 1) if (m := VAGUE_PAY.search(ln))]
    needed = bool(covered) or require_salary
    why = (", ".join(p["name"] for p in covered) if covered else "--require-salary")
    if covered:
        notes.append(f"pay range expected: location matches {why}")
    for no, m in ranges:
        try:
            low, high = number(m.group("a")), number(m.group("b"))
        except ValueError as exc:
            nv.append(f"line {no}: pay figure {exc} could not be read")
            continue
        cur = m.group("c1") or m.group("c2") or m.group("c3")
        if low > high:
            fails.append(f"line {no}: pay range {m.group(0).strip()} has its lowest figure above its highest")
        elif low <= 0:
            fails.append(f"line {no}: pay range {m.group(0).strip()} starts at zero")
        else:
            notes.append(f"pay range line {no}: {cur} {low:,.0f} to {high:,.0f}")
            if high > low * ratio:
                warns.append(f"line {no}: top of the range is more than {ratio} times the bottom; "
                             "some places expect a good-faith range")
    if needed and not ranges:
        if bare:
            nv.append(f"line {bare[0][0]}: range {bare[0][1]!r} has no currency, so it cannot be confirmed as pay")
        elif singles:
            fails.append(f"line {singles[0][0]}: single pay figure {singles[0][1]}; {why} expects a range")
        elif vague:
            fails.append(f"line {vague[0][0]}: '{vague[0][1]}' with no figures; {why} expects a pay range")
        else:
            fails.append(f"no pay range; {why} expects one")
    elif not needed:
        if not loc and not ranges:
            nv.append("pay range rule not judged: no location, so the places list cannot be matched")
        elif MODE_WORDS.search(mode_text) and "remote" in mode_text.lower() and not ranges:
            warns.append("remote role with no pay range: if it can be filled from a listed place, "
                         "run again with --jurisdiction <id>")
        elif loc:
            notes.append("no listed place matches the location, so a pay range is not expected")

    for t in words:
        for no, ln in enumerate(lines, 1):
            m = t["pattern"].search(ln)
            if m:
                msg = f"line {no}: '{m.group(0)}' ({t['category']}); suggest: {t.get('suggest', 'reword')}"
                (fails if t["level"] == "fail" else warns).append(msg)
    return fails, nv, warns, notes


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", help="a .md or .txt job post, or a folder of them")
    ap.add_argument("--places", default=str(PLACES_FILE), help="places file (default: the example list in references/)")
    ap.add_argument("--words", default=str(WORDS_FILE), help="word file (default: the example list in references/)")
    ap.add_argument("--jurisdiction", help="id or name of a places entry that covers the role")
    ap.add_argument("--require-salary", action="store_true", help="expect a pay range whatever the location")
    ap.add_argument("--out", help="write a JSON report to this NEW file")
    args = ap.parse_args()

    try:
        places, ratio = load_places(args.places)
        words = load_words(args.words)
    except SystemExit as exc:
        print(exc)
        return 2
    forced = None
    if args.jurisdiction:
        key = args.jurisdiction.lower()
        forced = next((p for p in places if key in (p["id"].lower(), p["name"].lower())), None)
        if not forced:
            print(f"known ids: {', '.join(p['id'] for p in places)}")
            print(f"blocked: --jurisdiction {args.jurisdiction} is not in the places file {args.places}")
            return 2
    if args.out and pathlib.Path(args.out).exists():
        print(f"blocked: {args.out} exists; give --out a new file name")
        return 2

    src = pathlib.Path(args.path)
    if not src.exists():
        print(f"blocked: {src} does not exist")
        return 2
    files = sorted(p for p in src.iterdir() if p.suffix.lower() in (".md", ".txt")) if src.is_dir() else [src]
    if not files:
        print(f"blocked: no job posts (.md or .txt) in {src}")
        return 2

    print(f"places file: {args.places} ({len(places)} entries)")
    print(f"word file: {args.words} ({len(words)} terms)")
    unverified = sum(1 for p in places if not p["verified"])
    if unverified:
        print(f"note: {unverified} places entries are marked unverified; confirm them with a qualified person")
    report, totals, unreadable = [], {"fail": 0, "nv": 0}, []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            unreadable.append(f"{f.name}: {exc.__class__.__name__}")
            continue
        if not text.strip():
            unreadable.append(f"{f.name}: empty")
            continue
        fails, nv, warns, notes = check_post(f, text, places, ratio, words, forced, args.require_salary)
        print(f"\n== {f.name}")
        for n in notes:
            print(f"  ok   {n}")
        for w in warns:
            print(f"  WARN {w}")
        for x in nv:
            print(f"  NOT VERIFIED {x}")
        for x in fails:
            print(f"  FAIL {x}")
        totals["fail"] += bool(fails)
        totals["nv"] += bool(nv) and not fails
        report.append({"file": f.name, "fail": fails, "not_verified": nv, "warn": warns, "ok": notes})

    checked = len(report)
    print(f"\n{checked} post(s) checked: {checked - totals['fail'] - totals['nv']} pass, {totals['fail']} fail, "
          f"{totals['nv']} not verified")
    if args.out:
        with open(args.out, "x", encoding="utf-8") as fh:
            json.dump({"posts": report, "unreadable": unreadable}, fh, indent=2)
        print(f"report written to {args.out}")
    if unreadable and not report:
        print(f"blocked: could not read any post ({'; '.join(unreadable)})")
        return 2
    for u in unreadable:
        print(f"NOT VERIFIED {u}")
    if totals["fail"]:
        bad = [r["file"] for r in report if r["fail"]]
        print(f"RESULT fail: {len(bad)} post(s) with problems: {', '.join(bad)}")
        return 1
    if totals["nv"] or unreadable:
        what = [r["file"] for r in report if r["not_verified"]] + [u.split(":")[0] for u in unreadable]
        print(f"RESULT not verified: {', '.join(what)}")
        return 2
    print(f"RESULT pass ({checked} post(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
