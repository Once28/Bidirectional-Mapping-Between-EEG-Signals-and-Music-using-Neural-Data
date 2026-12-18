#!/usr/bin/env python3
"""Check a contract (Markdown or plain text) against a playbook JSON, by rule. Read-only.

  contract_check.py contract.md                              uses the example playbook in references/
  contract_check.py contract.md --playbook our-playbook.json
  contract_check.py contract.txt --playbook p.json --json-out .mstack/contract-check.json

What it checks:
  required clauses  each clause in the playbook is present, found by a heading (Markdown "#", "12. Title",
                    "Section 4 Title", a bold or ALL CAPS line) or by one of its key phrases in the text
  risky clauses     each playbook pattern (unlimited liability, auto-renewal, exclusivity, non-compete in the
                    example) is flagged with its line, unless an exception pattern matches the same sentence;
                    the playbook sets whether a hit fails or warns
  parties           the parties named in the 'between X ("Role") and Y ("Role")' preamble; a party role word
                    from the playbook (Client, Vendor, ...) used but never defined fails; a party's legal name
                    with a different company suffix (Ltd / Limited / Inc ...) fails
  defined terms     a term defined twice fails; a term defined and never used again warns
  notice periods    "thirty (60) days" (words and digits disagree) fails; two different periods for the same
                    purpose (termination, renewal, cure) fail; a period outside the playbook's notice_days
                    range fails
  dates             an impossible date (31 February) fails; the start (effective, commencement) or end
                    (expiry) stated as two different dates fails; an end on or before the start fails;
                    "a term of N months" that does not match start and end fails; a numeric date such as
                    03/04/2026 is ambiguous and is listed as not verified

Playbook (JSON): {"required_clauses": [{"id", "headings": [...], "phrases": [...]}],
                  "risky_clauses": [{"id", "patterns": [regex...], "exceptions": [regex...], "severity": "fail"|"warn"}],
                  "party_roles": [...], "notice_days": {"min": 30, "max": 90}}
Each entry may wrap its content in {"value": ..., "source": ..., "checked": ..., "verified": ...}; entries
marked "verified": false are reported as such. The example playbook is made up: it is not a legal standard.

This is pattern matching on the words of the contract. It does not read meaning, and it is not legal advice;
a qualified lawyer signs off on any contract.

Exit codes: 0 = pass, 1 = fail (a rule above failed), 2 = not verified (a check could not run, such as no
            parties preamble or an ambiguous date) or blocked (no file, a .docx or .pdf, an unreadable
            playbook). The last line printed is the result.
"""
import argparse
import calendar
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
EXAMPLE = HERE.parent / "references" / "playbook-example.json"
BINARY = {".docx", ".doc", ".pdf", ".rtf", ".odt", ".pages"}
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
UNITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
SUFFIXES = ["Ltd", "Limited", "Inc", "Incorporated", "LLC", "LLP", "PLC", "GmbH", "Pvt Ltd", "Private Limited",
            "Corp", "Corporation", "Co", "SA", "BV", "AG", "Pty Ltd"]


def word_number(text):
    t = text.lower().replace("-", " ").split()
    if not t:
        return None
    total = 0
    for w in t:
        if w in TENS:
            total += TENS[w]
        elif w in UNITS:
            total += UNITS.index(w)
        elif w == "hundred":
            total = (total or 1) * 100
        else:
            return None
    return total


def unwrap(entry):
    if isinstance(entry, dict) and "value" in entry and isinstance(entry["value"], (dict, list)):
        inner = entry["value"]
        if isinstance(inner, dict):
            merged = dict(inner)
            merged.setdefault("id", entry.get("id"))
            merged["verified"] = entry.get("verified")
            return merged
        return inner
    return entry


def playbook_problem(pb):
    """Return why the playbook has the wrong shape, or None. A wrong shape blocks instead of crashing."""
    def str_list(v):
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    for key in ("required_clauses", "risky_clauses"):
        entries = pb.get(key, [])
        if not isinstance(entries, list):
            return f"'{key}' must be a list of objects"
        for i, e in enumerate(entries):
            e = unwrap(e)
            if not isinstance(e, dict):
                return f"'{key}' entry {i + 1} must be an object with an id"
            fields = ("headings", "phrases") if key == "required_clauses" else ("patterns", "exceptions")
            for f in fields:
                if f in e and not str_list(e[f]):
                    return f"'{key}' entry {e.get('id', i + 1)}: '{f}' must be a list of strings"
            if key == "risky_clauses":
                if not e.get("patterns"):
                    return f"'risky_clauses' entry {e.get('id', i + 1)} has no patterns"
                if str(e.get("severity", "fail")).lower() not in ("fail", "warn"):
                    return f"'risky_clauses' entry {e.get('id', i + 1)}: severity must be fail or warn"
    roles = unwrap(pb.get("party_roles", []))
    if not str_list(roles):
        return "'party_roles' must be a list of strings"
    nd = unwrap(pb.get("notice_days", {})) or {}
    if not isinstance(nd, dict) or any(k in nd and not isinstance(nd[k], (int, float)) for k in ("min", "max")):
        return "'notice_days' must be an object with numeric min and max"
    return None


def heading_of(line):
    s = line.strip()
    m = re.match(r"^#{1,6}\s+(.*)$", s)
    if m:
        return m.group(1)
    m = re.match(r"^\*\*(.+?)\*\*\s*$", s)
    if m:
        return m.group(1)
    m = re.match(r"^(?:(?:article|section|clause)\s+)?\d+(?:\.\d+)*\.?\s+([A-Z][^.]{0,70})$", s, re.I)
    if m:
        return m.group(1)
    if s and len(s.split()) <= 8 and s.upper() == s and re.search(r"[A-Z]{3}", s):
        return s
    return None


def clean_heading(h):
    h = re.sub(r"^(?:(?:article|section|clause)\s+)?\d+(?:\.\d+)*\.?\s*", "", h.strip(), flags=re.I)
    return re.sub(r"[*_#:]+", "", h).strip().lower()


def sentences(text):
    """(sentence, line number) pairs; headings and blank lines end a sentence."""
    out = []
    buf, start = [], None
    for no, line in enumerate(text.split("\n"), 1):
        if not line.strip() or heading_of(line):
            if buf:
                out.append((" ".join(buf), start))
                buf, start = [], None
            if line.strip():
                out.append((line.strip(), no))
            continue
        parts = re.split(r"(?<=[.;])\s+(?=[A-Z(\"])", line.strip())
        for i, part in enumerate(parts):
            if start is None:
                start = no
            buf.append(part)
            if i < len(parts) - 1 or re.search(r"[.;]$", part):
                out.append((" ".join(buf), start))
                buf, start = [], None
    if buf:
        out.append((" ".join(buf), start))
    return out


def find_dates(sentence):
    """Yield (kind, value, text, position): kind is 'date', 'bad' (impossible) or 'ambiguous'."""
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", sentence):
        yield parse(int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(0)) + (m.start(),)
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b", sentence):
        mon = MONTHS.get(m.group(2).lower())
        if mon:
            yield parse(int(m.group(3)), mon, int(m.group(1)), m.group(0)) + (m.start(),)
    for m in re.finditer(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", sentence):
        mon = MONTHS.get(m.group(1).lower())
        if mon:
            yield parse(int(m.group(3)), mon, int(m.group(2)), m.group(0)) + (m.start(),)
    for m in re.finditer(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b", sentence):
        a, b = int(m.group(1)), int(m.group(2))
        if a <= 12 and b <= 12 and a != b:
            yield ("ambiguous", None, m.group(0), m.start())
        else:
            day, mon = (a, b) if a > 12 else (b, a)
            yield parse(int(m.group(3)), mon, day, m.group(0)) + (m.start(),)


def parse(y, mo, d, text):
    try:
        return ("date", datetime.date(y, mo, d), text)
    except ValueError:
        return ("bad", None, text)


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    m += 1
    return datetime.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


NUM = r"(?:(?P<w>[A-Za-z]+(?:[- ][A-Za-z]+)?)\s*\(\s*(?P<d>\d+)\s*\)|(?P<n>\d+)|(?P<o>[A-Za-z]+(?:-[A-Za-z]+)?))"
PERIOD = re.compile(NUM + r"\s+(?:business\s+|calendar\s+|working\s+)?(?P<u>days?|months?|weeks?)\b", re.I)


def periods(sentence):
    for m in PERIOD.finditer(sentence):
        unit = m.group("u").lower().rstrip("s")
        if m.group("d"):
            digits = int(m.group("d"))
            words = word_number(m.group("w").split()[-1] if " " in m.group("w") and word_number(m.group("w")) is None
                                else m.group("w"))
            yield digits, words, unit, m.group(0), m.start(), m.end()
        elif m.group("n"):
            yield int(m.group("n")), None, unit, m.group(0), m.start(), m.end()
        else:
            w = word_number(m.group("o"))
            if w is not None:
                yield w, None, unit, m.group(0), m.start(), m.end()


def to_days(n, unit):
    return n * {"day": 1, "week": 7, "month": 30}[unit]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("contract", type=pathlib.Path, help="the contract, .md or .txt")
    ap.add_argument("--playbook", type=pathlib.Path, help="playbook JSON (default: the example in references/)")
    ap.add_argument("--json-out", type=pathlib.Path, help="also write findings to this NEW file (refuses to overwrite)")
    args = ap.parse_args()

    src = args.contract
    if not src.exists() or not src.is_file():
        print(f"blocked: contract file {src} not found")
        return 2
    if src.suffix.lower() in BINARY:
        print(f"blocked: {src.name} is {src.suffix}; export it to .md or .txt first (this script reads text only)")
        return 2
    try:
        text = src.read_text(encoding="utf-8-sig")
    except (UnicodeDecodeError, OSError) as exc:
        print(f"blocked: cannot read {src} as UTF-8 text ({exc})")
        return 2
    text = text.replace("\r\n", "\n").replace("“", '"').replace("”", '"').replace("’", "'")
    if len(text.split()) < 20:
        print(f"blocked: {src.name} has {len(text.split())} words; that is not a contract to check")
        return 2

    pb_path = args.playbook or EXAMPLE
    try:
        playbook = json.loads(pb_path.read_text(encoding="utf-8"))
        if not isinstance(playbook, dict):
            raise ValueError("top level is not an object")
    except (OSError, ValueError) as exc:
        print(f"blocked: cannot read playbook {pb_path} ({exc})")
        return 2
    problem = playbook_problem(playbook)
    if problem:
        print(f"blocked: playbook {pb_path} has the wrong shape: {problem}")
        return 2
    if not playbook.get("required_clauses") and not playbook.get("risky_clauses"):
        print(f"blocked: playbook {pb_path} lists no required_clauses and no risky_clauses; there is nothing to check against")
        return 2
    if args.json_out and args.json_out.exists():
        print(f"blocked: {args.json_out} exists; give a new file name for --json-out")
        return 2

    fails, unverified, warns = [], [], []
    print(f"contract: {src}")
    print(f"playbook: {pb_path}" + ("  (the made-up example; use your own with --playbook)" if not args.playbook else ""))
    if playbook.get("verified") is False:
        print("note: playbook entries are marked verified: false (not checked against a primary source)")

    lines = text.split("\n")
    heads = [(no, clean_heading(h)) for no, ln in enumerate(lines, 1) if (h := heading_of(ln))]
    sents = sentences(text)
    flat = re.sub(r"\s+", " ", text).lower()

    # required clauses
    req = [unwrap(e) for e in playbook.get("required_clauses", [])]
    print(f"\nCHECK required clauses: {len(req)} in playbook, {len(heads)} headings in contract")
    for r in req:
        rid = r.get("id", "?")
        hit = None
        for no, h in heads:
            if any(k.lower() in h for k in r.get("headings", [])):
                hit = f"heading '{h}' (line {no})"
                break
        if not hit:
            for p in r.get("phrases", []):
                pos = flat.find(re.sub(r"\s+", " ", p.lower()))
                if pos >= 0:
                    hit = f"phrase '{p}'"
                    break
        if hit:
            print(f"  ok   {rid}: found by {hit}")
        elif not r.get("headings") and not r.get("phrases"):
            unverified.append(f"required clause {rid}: the playbook gives no heading or phrase to look for")
            print(f"  NOT VERIFIED {rid}: no heading or phrase in the playbook")
        else:
            fails.append(f"required clause missing: {rid}")
            print(f"  FAIL {rid}: missing (looked for headings {r.get('headings', [])} and phrases {r.get('phrases', [])})")

    # risky clauses
    risky = [unwrap(e) for e in playbook.get("risky_clauses", [])]
    print(f"\nCHECK risky clauses: {len(risky)} patterns in playbook")
    for r in risky:
        rid, sev = r.get("id", "?"), str(r.get("severity", "fail")).lower()
        try:
            pats = [re.compile(p, re.I) for p in r.get("patterns", [])]
            excs = [re.compile(p, re.I) for p in r.get("exceptions", [])]
        except re.error as exc:
            print(f"blocked: playbook pattern for {rid} is not a valid regular expression ({exc})")
            return 2
        hits = [(s, no) for s, no in sents if any(p.search(s) for p in pats) and not any(e.search(s) for e in excs)]
        if not hits:
            print(f"  ok   {rid}: not found")
        for s, no in hits:
            msg = f"{rid} at line {no}: \"{s[:110]}{'...' if len(s) > 110 else ''}\""
            if sev == "warn":
                warns.append(f"risky clause {msg}")
                print(f"  WARN {msg}")
            else:
                fails.append(f"risky clause {rid} (line {no})")
                print(f"  FAIL {msg}")

    # defined terms
    defs = {}
    for no, ln in enumerate(lines, 1):
        for m in re.finditer(r"\(\s*(?:the|each|together|collectively|a|an)?\s*(?:the\s+)?(?:a\s+)?\"([A-Z][A-Za-z0-9&' -]{0,40})\"\s*\)", ln):
            defs.setdefault(m.group(1).strip(), []).append(no)
        for m in re.finditer(r"\"([A-Z][A-Za-z0-9&' -]{0,40})\"\s+(?:means|shall mean|has the meaning|refers to|is defined)", ln):
            defs.setdefault(m.group(1).strip(), []).append(no)
    print(f"\nCHECK defined terms: {len(defs)} found")
    for term, where in sorted(defs.items()):
        if len(where) > 1:
            fails.append(f"\"{term}\" defined more than once (lines {', '.join(map(str, where))})")
            print(f"  FAIL \"{term}\" is defined {len(where)} times (lines {', '.join(map(str, where))})")
        uses = len(re.findall(r"(?<![\"A-Za-z])" + re.escape(term) + r"(?![\"A-Za-z])", text))
        if uses == 0:
            warns.append(f"\"{term}\" defined (line {where[0]}) but never used")
            print(f"  WARN \"{term}\" is defined at line {where[0]} and never used again")
    if defs and not any(len(w) > 1 for w in defs.values()):
        print("  ok   no term defined twice")

    # parties
    roles = unwrap(playbook.get("party_roles", []))
    roles = [x for x in (roles if isinstance(roles, list) else []) if isinstance(x, str)]
    print("\nCHECK parties")
    pre = next(((s, no) for s, no in sents[:40] if re.search(r"\bbetween\b", s, re.I) and '"' in s), None)
    parties = []
    if pre:
        body = re.split(r"\bbetween\b", pre[0], maxsplit=1, flags=re.I)[1]
        for m in re.finditer(r"(?:^|\band\b|;)\s*(.+?)\s*\(([^()]*?)\"([A-Z][A-Za-z ]+)\"\s*\)", body):
            name = re.split(r",", m.group(1))[0].strip(" ,")
            parties.append((name, m.group(3)))
    if len(parties) < 2:
        unverified.append("parties: no 'between X (\"Role\") and Y (\"Role\")' preamble found, so party names were not checked")
        print("  NOT VERIFIED no preamble naming two parties with defined roles")
    else:
        party_roles = {r for _, r in parties}
        for name, role in parties:
            print(f"  party \"{role}\" = {name}")
        for word in roles:
            if word in party_roles or word in defs:
                continue
            m = re.search(r"\b(?:[Tt]he|[Aa]n?|[Ee]ach|[Ss]uch)\s+" + re.escape(word) + r"\b", text)
            if m:
                no = text[:m.start()].count("\n") + 1
                fails.append(f"party called '{word}' at line {no}, but the parties are {', '.join(sorted(party_roles))}")
                print(f"  FAIL line {no} says '{m.group(0)}', but the parties are defined as {', '.join(sorted(party_roles))}")
        suff = "|".join(re.escape(s) for s in sorted(SUFFIXES, key=len, reverse=True))
        for name, role in parties:
            m = re.match(r"^(.*?)[\s,]+(" + suff + r")\.?$", name)
            if not m:
                continue
            stem, own = m.group(1), m.group(2)
            for o in re.finditer(re.escape(stem) + r"[\s,]+(" + suff + r")\b\.?", text):
                if o.group(1) != own:
                    no = text[:o.start()].count("\n") + 1
                    fails.append(f"{role} named '{name}' and '{o.group(0).strip()}' (line {no})")
                    print(f"  FAIL \"{role}\" is '{name}' in the preamble but '{o.group(0).strip()}' at line {no}")
                    break
        if not any(f.startswith("party called") or " named '" in f for f in fails):
            print("  ok   party names and role words used consistently")

    # notice periods
    nd = unwrap(playbook.get("notice_days", {})) or {}
    lo, hi = nd.get("min"), nd.get("max")
    print("\nCHECK notice periods" + (f" (playbook range {lo} to {hi} days)" if lo is not None or hi is not None else ""))
    topics = {}
    found = 0
    for s, no in sents:
        low = s.lower()
        for digits, words, unit, raw, a, b in periods(s):
            if words is not None and words != digits:
                fails.append(f"'{raw}' at line {no}: words say {words}, digits say {digits}")
                print(f"  FAIL line {no}: '{raw}' (words say {words}, digits say {digits})")
            after, before = low[b:b + 25], low[max(0, a - 30):a]
            if "notice" in after or re.search(r"notice(?: period)? of(?: at least| not less than)?\s*$", before):
                topic = "renewal" if "renew" in low else "termination" if "terminat" in low else "notice"
            elif re.search(r"\b(?:cure|remed)", low) and "within" in before:
                topic = "cure"
            else:
                continue
            found += 1
            topics.setdefault(topic, []).append((digits, unit, no, raw))
            if topic != "cure":
                days = to_days(digits, unit)
                if (lo is not None and days < lo) or (hi is not None and days > hi):
                    fails.append(f"{topic} notice '{raw}' at line {no} is outside the playbook range {lo} to {hi} days")
                    print(f"  FAIL line {no}: {topic} notice '{raw}' is outside {lo} to {hi} days")
    for topic, items in sorted(topics.items()):
        vals = {to_days(d, u) for d, u, _, _ in items}
        if len(vals) > 1:
            where = "; ".join(f"'{raw}' line {no}" for _, _, no, raw in items)
            fails.append(f"{topic} notice stated differently: {where}")
            print(f"  FAIL {topic} notice differs: {where}")
        else:
            print(f"  ok   {topic} notice: {items[0][3]} ({len(items)} mention(s))")
    if not found:
        print("  no notice periods found")

    # dates
    print("\nCHECK dates")
    starts, ends, term = {}, {}, None
    for s, no in sents:
        low = s.lower()
        m = re.search(r"\bterm\s+of\s+" + NUM + r"\s+(?P<u>months?|years?)\b", s, re.I)
        if m:
            n = int(m.group("d") or m.group("n") or word_number(m.group("o") or m.group("w") or "") or 0)
            if n:
                term = (n * (12 if m.group("u").lower().startswith("year") else 1), no, m.group(0))
        for kind, val, raw, pos in find_dates(s):
            if kind == "bad":
                fails.append(f"impossible date '{raw}' at line {no}")
                print(f"  FAIL line {no}: '{raw}' is not a real date")
                continue
            if kind == "ambiguous":
                unverified.append(f"date '{raw}' at line {no} is ambiguous (day/month order)")
                print(f"  NOT VERIFIED line {no}: '{raw}' could be day/month or month/day; write it as 2026-03-04")
                continue
            head = low[:pos]
            e = max((mm.end() for mm in re.finditer(r"\b(?:expir|end date|ending|ends|until|terminat\w* on)", head)), default=-1)
            st = max((mm.end() for mm in re.finditer(r"\b(?:effective|commenc|start)", head)), default=-1)
            if e > st:
                ends.setdefault(val, []).append(no)
            elif st > e:
                starts.setdefault(val, []).append(no)
    for label, group in (("start", starts), ("end", ends)):
        if len(group) > 1:
            where = "; ".join(f"{d} (line {', '.join(map(str, n))})" for d, n in sorted(group.items()))
            fails.append(f"{label} date stated differently: {where}")
            print(f"  FAIL {label} date stated as {where}")
        elif group:
            d = next(iter(group))
            print(f"  ok   {label} date {d}")
    if len(starts) == 1 and len(ends) == 1:
        st, en = next(iter(starts)), next(iter(ends))
        if en <= st:
            fails.append(f"end date {en} is not after start date {st}")
            print(f"  FAIL end date {en} is not after start date {st}")
        elif term:
            want = add_months(st, term[0])
            if en not in (want, want - datetime.timedelta(days=1)):
                fails.append(f"'{term[2]}' (line {term[1]}) from {st} ends {want - datetime.timedelta(days=1)}, but the end date is {en}")
                print(f"  FAIL '{term[2]}' (line {term[1]}) from {st} ends on {want - datetime.timedelta(days=1)}, not {en}")
            else:
                print(f"  ok   '{term[2]}' matches {st} to {en}")
    if not starts and not ends:
        print("  no start or end date found")

    print()
    for w in warns:
        print(f"warning: {w}")
    report = {"contract": str(src), "playbook": str(pb_path), "fail": fails, "not_verified": unverified, "warn": warns}
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        with open(args.json_out, "x", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print(f"findings written to {args.json_out}")
    print("This is pattern matching against the playbook, not legal advice; a qualified lawyer signs off.")
    if fails:
        tail = f", {len(unverified)} not verified" if unverified else ""
        print(f"RESULT fail: {len(fails)} problem(s){tail}: " + "; ".join(fails[:4]) + (" ..." if len(fails) > 4 else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: " + "; ".join(unverified[:3]))
        return 2
    print(f"RESULT pass: {len(req)} required clauses present, no failing risky clause, terms, parties, notices and dates consistent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
