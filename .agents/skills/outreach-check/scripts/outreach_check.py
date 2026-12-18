#!/usr/bin/env python3
"""Check outreach email drafts before they are sent: placeholders, subject, unsubscribe, sender address, links,
spam words and daily send volume. Read-only; it never sends anything and makes no network call.

  outreach_check.py drafts/                              a folder of .md, .txt, .html or .eml drafts
  outreach_check.py email.md --merge recipients.csv      render the template for every recipient
  outreach_check.py sequence.csv --merge leads.csv --start 2026-12-14 --daily-limit 50
  outreach_check.py drafts/ --schedule sends.csv --daily-limit 200
  outreach_check.py drafts/ --footer footer.md --address "12 Example Road, Pune 411001"

Input:
  - a draft file or a folder of them (.md, .markdown, .txt, .html, .htm, .eml). A draft may start with front
    matter (--- subject: ... ---) or header lines (Subject: ..., From: ...) followed by a blank line.
  - or a sequence CSV with columns step, day, subject, body (one row per email in the sequence).
  --merge CSV     recipients, one row each; template placeholders are filled from its columns
  --footer FILE   text your sending tool adds to every email (an unsubscribe line, an address)
  --address TEXT  your postal address as it should appear; else a postal-looking line is searched for
  --schedule CSV  planned sends: columns date and count
  --daily-limit N most emails to send on one day
  --start DATE    with a sequence CSV and --merge: the date of day 0, so sends per date can be counted

Checks per email:
  - unfilled placeholders: {{x}}, {x}, [First Name], <COMPANY>, %NAME%, TODO, TBD, XXX         (fail)
    with --merge: each placeholder needs a column, and no recipient may have an empty value       (fail)
    merge tags your sending tool fills (references/esp-tags.json) are not placeholders
  - a subject line                                                                              (fail if missing)
    longer than references/limits.json subject_max_chars                                       (warning)
  - an unsubscribe link or opt-out line                                                         (fail if missing)
  - a postal address for the sender                                                             (fail if missing)
  - links: listed with their domains; http:// links warn; link text that shows one domain while
    the link goes to another                                                                   (fail)
  - spam-trigger phrases from references/spam-words.json                                        (warning)
  - with --daily-limit: emails per day above the limit                                          (fail)

End states (the last line printed):
  RESULT pass               every check ran and none failed (warnings are listed)
  RESULT fail: ...          at least one check failed
  RESULT not verified: ...  a draft could not be read, or a daily limit was given with nothing to count
  blocked: ...              no drafts found, an unreadable --merge/--schedule/--footer file, a bad option
Exit codes: 0 pass, 1 fail, 2 not verified or blocked.

This checks the text of your emails. It is not legal advice on email or privacy law.
"""
import argparse
import collections
import csv
import datetime
import email
import email.policy
import html
import json
import pathlib
import re
import sys

REFS = pathlib.Path(__file__).resolve().parent.parent / "references"
DRAFT_EXT = {".md", ".markdown", ".txt", ".html", ".htm", ".eml"}

PLACEHOLDER_PATTERNS = [
    ("{{}}", re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")),
    ("{}", re.compile(r"(?<![{])\{([A-Za-z_][A-Za-z0-9_ .-]{0,40})\}(?![}])")),
    ("[]", re.compile(r"\[([A-Za-z][A-Za-z0-9 _.'-]{0,40})\](?!\()")),
    ("<>", re.compile(r"<([A-Z][A-Z0-9_ ]{1,40})>")),
    ("%%", re.compile(r"%([A-Za-z_][A-Za-z0-9_]{1,40})%")),
]
TODO = re.compile(r"\b(TODO|TBD|XXX+|FIXME)\b")
URL = re.compile(r"https?://[^\s<>\"')\]]+", re.I)
HREF = re.compile(r"<a\s[^>]*href\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
MDLINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", re.I)
DOMAINISH = re.compile(r"(?:https?://)?(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,})(?:[/:?#]|$)", re.I)
OPT_OUT = re.compile(r"unsubscribe|opt[\s-]?out|stop receiving|reply (with )?['\"]?stop|no longer (wish|want) to receive", re.I)
STREET = re.compile(r"\b\d+[A-Za-z]?\s*,?\s+[A-Za-z][A-Za-z .'-]*\b(street|st|road|rd|avenue|ave|lane|ln|boulevard|blvd|"
                    r"drive|dr|way|place|pl|square|sq|floor|suite|nagar|marg|block|sector)\b", re.I)
POSTCODE = re.compile(r"\b(\d{5}(-\d{4})?|\d{3}\s?\d{3}|[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2}|\d{4})\b")
PO_BOX = re.compile(r"\bP\.?\s?O\.?\s+Box\s+\d+", re.I)


def blocked(text):
    print(f"blocked: {text}")
    return 2


def load_json(name):
    return json.loads((REFS / name).read_text(encoding="utf-8"))


def norm_key(text):
    return re.sub(r"[\s_.\-']", "", text).lower()


def read_text(path):
    data = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("cannot decode the text")


def split_headers(text):
    """Return (headers dict, body) from front matter or leading Subject:/From: lines."""
    headers = {}
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                for line in lines[1:i]:
                    if ":" in line:
                        k, v = line.split(":", 1)
                        headers[k.strip().lower()] = v.strip().strip("\"'")
                return headers, "\n".join(lines[i + 1:])
        return headers, text
    i = 0
    while i < len(lines) and re.match(r"^(subject|from|to|reply-to|preheader)\s*:", lines[i], re.I):
        k, v = lines[i].split(":", 1)
        headers[k.strip().lower()] = v.strip()
        i += 1
    if headers and (i == len(lines) or not lines[i].strip()):
        return headers, "\n".join(lines[i + 1:])
    return ({}, text) if not headers else (headers, "\n".join(lines[i:]))


def eml_message(path):
    msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    parts = []
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() in ("text/plain", "text/html") and not part.is_attachment():
                parts.append(part.get_content())
    else:
        parts.append(msg.get_content())
    return {"subject": str(msg.get("subject") or ""), "from": str(msg.get("from") or "")}, "\n".join(parts)


def load_drafts(target):
    """Return (emails, unreadable). Each email: dict name, subject, sender, body, step, day."""
    emails, unreadable = [], []
    if target.is_dir():
        files = sorted(p for p in target.rglob("*") if p.is_file() and p.suffix.lower() in DRAFT_EXT | {".csv"}
                       and not any(part.startswith(".") for part in p.relative_to(target).parts))
        base = target
    else:
        files, base = [target], target.parent
    for path in files:
        name = str(path.relative_to(base))
        try:
            if path.suffix.lower() == ".csv":
                emails.extend(load_sequence(path, name))
            elif path.suffix.lower() == ".eml":
                head, body = eml_message(path)
                emails.append({"name": name, "subject": head["subject"], "sender": head["from"], "body": body})
            elif path.suffix.lower() in DRAFT_EXT:
                head, body = split_headers(read_text(path))
                emails.append({"name": name, "subject": head.get("subject", ""), "sender": head.get("from", ""),
                               "body": body})
            else:
                unreadable.append((name, "not a draft file type"))
        except (OSError, ValueError, KeyError) as exc:
            unreadable.append((name, str(exc)))
    return emails, unreadable


def load_sequence(path, name):
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        cols = {norm_key(c): c for c in (reader.fieldnames or [])}
        if "subject" not in cols or "body" not in cols:
            raise ValueError(f"a sequence CSV needs subject and body columns; found {', '.join(reader.fieldnames or [])}")
        out = []
        for n, row in enumerate(reader, 2):
            step = (row.get(cols.get("step", ""), "") or str(n - 1)).strip()
            day_text = (row.get(cols.get("day", ""), "") or "").strip()
            try:
                day = int(day_text) if day_text else None
            except ValueError:
                raise ValueError(f"line {n}: day '{day_text}' is not a whole number")
            out.append({"name": f"{name} step {step}", "subject": (row[cols["subject"]] or "").strip(),
                        "sender": "", "body": (row[cols["body"]] or "").replace("\\n", "\n"), "day": day})
        if not out:
            raise ValueError("the sequence CSV has no rows")
        return out


def strip_tags(text):
    return html.unescape(re.sub(r"<[^>]+>", " ", text))


def find_placeholders(text, esp_tags):
    """Return list of (raw, key) placeholders, ignoring the sending tool's merge tags."""
    masked = text
    for tag in esp_tags:
        masked = masked.replace(tag, " ")
    # mask html tags so <a href> or <p> are never read as <COMPANY>
    masked = re.sub(r"</?[a-z][^>]*>", " ", masked)
    found, seen = [], set()
    for kind, rx in PLACEHOLDER_PATTERNS:
        for m in rx.finditer(masked):
            raw = m.group(0)
            if kind == "[]" and re.fullmatch(r"\[\s*[xX ]?\s*\]", raw):
                continue
            if raw not in seen:
                seen.add(raw)
                found.append((raw, norm_key(m.group(1))))
    return found


def domain_of(text):
    m = DOMAINISH.search(text.strip())
    return m.group(1).lower() if m else None


def same_site(a, b):
    a, b = a.removeprefix("www."), b.removeprefix("www.")
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def check_links(body):
    """Return (links list of (url, domain), fails, warns)."""
    fails, warns, links = [], [], []
    pairs = [(m.group(1), strip_tags(m.group(2)).strip()) for m in HREF.finditer(body)]
    pairs += [(m.group(2), m.group(1).strip()) for m in MDLINK.finditer(body)]
    seen = set()
    for href, label in pairs:
        target = domain_of(href)
        shown = domain_of(label) if DOMAINISH.fullmatch(label.strip().rstrip("/") + "/") or label.lower().startswith(("http", "www.")) else None
        if shown and target and not same_site(shown, target):
            fails.append(f"link text shows {shown} but goes to {target} ({href})")
    for url in [h for h, _ in pairs] + URL.findall(body):
        url = url.rstrip(".,;")
        if url in seen or not url.lower().startswith("http"):
            continue
        seen.add(url)
        links.append((url, domain_of(url) or "?"))
        if url.lower().startswith("http://"):
            warns.append(f"link is not https: {url}")
    return links, fails, warns


def has_address(text, address):
    if address:
        return norm_key(address) in norm_key(text)
    for line in strip_tags(text).splitlines():
        if PO_BOX.search(line):
            return True
        if STREET.search(line) and (POSTCODE.search(line) or "," in line):
            return True
    return False


def render(text, values):
    def sub(rx, s):
        return rx.sub(lambda m: values.get(norm_key(m.group(1)), m.group(0)), s)
    for _, rx in PLACEHOLDER_PATTERNS:
        text = sub(rx, text)
    return text


def parse_date(text):
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    raise ValueError(f"'{text}' is not a date (use YYYY-MM-DD)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", help="a draft file, a folder of drafts, or a sequence CSV")
    ap.add_argument("--merge", help="recipients CSV used to fill the placeholders")
    ap.add_argument("--footer", help="text file your sending tool adds to every email")
    ap.add_argument("--address", help="your postal address as it should appear in the email")
    ap.add_argument("--schedule", help="CSV of planned sends: date, count")
    ap.add_argument("--daily-limit", type=int, help="most emails to send on one day")
    ap.add_argument("--start", help="with a sequence CSV and --merge: the date of day 0 (YYYY-MM-DD)")
    ap.add_argument("--subject-max", type=int, help="override subject_max_chars")
    args = ap.parse_args()

    target = pathlib.Path(args.target)
    if not target.exists():
        return blocked(f"{target} does not exist")
    if args.daily_limit is not None and args.daily_limit < 1:
        return blocked("--daily-limit must be 1 or more")
    if args.schedule and args.daily_limit is None:
        return blocked("--schedule needs --daily-limit to compare against")

    try:
        limits = load_json("limits.json")
        spam = load_json("spam-words.json")
        esp = load_json("esp-tags.json")
    except (OSError, ValueError) as exc:
        return blocked(f"cannot read references: {exc}")
    subject_max = args.subject_max or limits["subject_max_chars"]["value"]
    unsub_tags, addr_tags = esp.get("unsubscribe", []), esp.get("address", [])
    esp_tags = unsub_tags + addr_tags

    footer = ""
    if args.footer:
        try:
            footer = read_text(pathlib.Path(args.footer))
        except (OSError, ValueError) as exc:
            return blocked(f"cannot read --footer {args.footer}: {exc}")

    recipients, merge_cols = None, {}
    if args.merge:
        try:
            with open(args.merge, newline="", encoding="utf-8-sig") as fh:
                reader = csv.DictReader(fh)
                merge_cols = {norm_key(c): c for c in (reader.fieldnames or [])}
                recipients = list(reader)
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            return blocked(f"cannot read --merge {args.merge}: {exc}")
        if not recipients:
            return blocked(f"--merge {args.merge} has no recipient rows")

    emails, unreadable = load_drafts(target)
    if not emails:
        detail = f"; unreadable: {'; '.join(f'{n} ({r})' for n, r in unreadable)}" if unreadable else ""
        return blocked(f"no email drafts found in {target} (.md, .txt, .html, .eml or a sequence CSV){detail}")

    print(f"outreach check: {len(emails)} email(s) from {target}"
          + (f", {len(recipients)} recipient(s) from {args.merge}" if recipients is not None else ""))
    print("This checks the text of the emails only; it is not legal advice on email or privacy law.")
    print(f"note: subject limit {subject_max} characters and the spam-word list are conventions (unverified); they only warn.")

    total_fail, total_warn = 0, 0
    for mail in emails:
        fails, warns, oks = [], [], []
        body = mail["body"] + ("\n" + footer if footer else "")
        subject = mail["subject"].strip()
        whole = subject + "\n" + body

        # placeholders
        holders = find_placeholders(whole, esp_tags)
        todo = sorted(set(TODO.findall(whole)))
        if todo:
            fails.append(f"unfinished marker(s) in the text: {', '.join(todo)}")
        if recipients is None:
            if holders:
                fails.append("unfilled placeholder(s): " + ", ".join(raw for raw, _ in holders)
                             + " (pass --merge recipients.csv if a sending tool fills them)")
            else:
                oks.append("no unfilled placeholders")
        else:
            missing = [raw for raw, key in holders if key not in merge_cols]
            if missing:
                fails.append("placeholder(s) with no column in the merge file: " + ", ".join(missing)
                             + f" (columns: {', '.join(merge_cols.values())})")
            empty = collections.defaultdict(list)
            for n, row in enumerate(recipients, 2):
                for raw, key in holders:
                    if key in merge_cols and not (row.get(merge_cols[key]) or "").strip():
                        empty[raw].append(str(n))
            for raw, rows in empty.items():
                shown = ", ".join(rows[:8]) + (f" and {len(rows) - 8} more" if len(rows) > 8 else "")
                fails.append(f"{raw} is empty for {len(rows)} recipient(s): merge file line(s) {shown}")
            if not missing and not empty:
                oks.append(f"every placeholder filled for all {len(recipients)} recipients"
                           if holders else "no placeholders to fill")
            if recipients and not missing:
                values = {k: (recipients[0].get(c) or "") for k, c in merge_cols.items()}
                sample = render(subject, values)
                if sample:
                    oks.append(f"first recipient's subject renders as: {sample}")

        # subject
        if not subject:
            fails.append("no subject line (add Subject: or front matter, or a subject column)")
        else:
            length = len(render(subject, {k: (recipients[0].get(c) or "") for k, c in merge_cols.items()})
                         if recipients else subject)
            if length > subject_max:
                warns.append(f"subject is {length} characters; over the {subject_max}-character convention")
            else:
                oks.append(f"subject present ({length} characters)")

        # unsubscribe and address
        if OPT_OUT.search(strip_tags(body)) or any(tag in body for tag in unsub_tags):
            oks.append("unsubscribe or opt-out present")
        else:
            fails.append("no unsubscribe link or opt-out line (use --footer if your sending tool adds one)")
        if has_address(body, args.address) or any(tag in body for tag in addr_tags):
            oks.append("sender postal address present")
        else:
            fails.append("no postal address for the sender found"
                         + (f" (looked for '{args.address}')" if args.address else " (or give it with --address)"))

        # links
        links, lfails, lwarns = check_links(body)
        fails += lfails
        warns += lwarns
        if links:
            oks.append("links: " + "; ".join(f"{d} ({u})" for u, d in links[:10])
                       + (f" and {len(links) - 10} more" if len(links) > 10 else ""))

        # spam words
        low = whole.lower()
        hits = [p for p in spam.get("phrases", []) if p.lower() in low]
        if hits:
            warns.append("spam-trigger phrase(s): " + ", ".join(f"'{h}'" for h in hits))

        print(f"\n== {mail['name']}" + (f" (day {mail['day']})" if mail.get("day") is not None else ""))
        for line in fails:
            print(f"  FAIL {line}")
        for line in warns:
            print(f"  WARN {line}")
        for line in oks:
            print(f"  ok   {line}")
        total_fail += len(fails)
        total_warn += len(warns)

    # volume
    not_verified = []
    if args.daily_limit is not None:
        per_day = collections.Counter()
        if args.schedule:
            try:
                with open(args.schedule, newline="", encoding="utf-8-sig") as fh:
                    reader = csv.DictReader(fh)
                    cols = {norm_key(c): c for c in (reader.fieldnames or [])}
                    if "date" not in cols or "count" not in cols:
                        return blocked(f"--schedule needs date and count columns; found {', '.join(reader.fieldnames or [])}")
                    for n, row in enumerate(reader, 2):
                        try:
                            per_day[parse_date(row[cols["date"]]).isoformat()] += int(row[cols["count"]])
                        except (ValueError, TypeError) as exc:
                            return blocked(f"--schedule line {n}: {exc}")
            except (OSError, csv.Error) as exc:
                return blocked(f"cannot read --schedule {args.schedule}: {exc}")
        elif any(m.get("day") is not None for m in emails) and recipients is not None:
            start = None
            if args.start:
                try:
                    start = parse_date(args.start)
                except ValueError as exc:
                    return blocked(str(exc))
            for mail in emails:
                if mail.get("day") is None:
                    continue
                key = (start + datetime.timedelta(days=mail["day"])).isoformat() if start else f"day {mail['day']}"
                per_day[key] += len(recipients)
        else:
            not_verified.append("a daily limit was given but there is nothing to count: pass --schedule, "
                                "or a sequence CSV with a day column and --merge")
        if per_day:
            print(f"\n== sends per day (limit {args.daily_limit})")
            for day in sorted(per_day):
                over = per_day[day] > args.daily_limit
                print(f"  {'FAIL' if over else 'ok  '} {day}: {per_day[day]}" + (" over the limit" if over else ""))
                total_fail += over

    for name, reason in unreadable:
        not_verified.append(f"{name} could not be read ({reason})")

    print(f"\nsummary: {len(emails)} email(s), {total_fail} failure(s), {total_warn} warning(s)")
    if total_fail:
        print(f"RESULT fail: {total_fail} problem(s) to fix before sending")
        return 1
    if not_verified:
        print("RESULT not verified: " + "; ".join(not_verified))
        return 2
    print("RESULT pass" + (f" with {total_warn} warning(s)" if total_warn else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
