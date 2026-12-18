#!/usr/bin/env python3
"""Triage a support ticket export: tag each ticket by type and urgency from keyword rules, list SLA breaches
against first-response and resolution targets per priority, and count repeat issues. Read-only.

  ticket_triage.py tickets.csv                              one row per ticket
  ticket_triage.py tickets.json                             a list of ticket objects, or {"tickets": [...]}
  ticket_triage.py tickets.csv --rules my-rules.json --as-of "2026-12-10 09:00"
  ticket_triage.py tickets.csv --map created="Opened On" --map customer="Requester"
  ticket_triage.py tickets.csv --out tagged.csv             also write the tags to a NEW file (never overwrites)

What it does, per ticket:
  type        every type whose keywords appear in the subject, body or tags (whole words, case ignored);
              the first type listed in the rules is the main one; no match = "untagged" (listed, not a failure)
  urgency     "urgent-words" when an urgent keyword appears; a ticket with urgent words whose priority is
              below the rules' min_priority FAILS as under-prioritised
  first reply first_response - created, in calendar hours, against the priority's first_response_hours
  resolution  resolved - created against resolution_hours; an open ticket past its target on --as-of is a breach
  repeats     the same customer with the same main type twice or more, and the same subject (numbers masked)
              --repeat-min times or more; counted and listed for information, not a failure

The SLA clock is calendar hours. Business hours, holidays and time paused while waiting on the customer are
not modelled; say so when reporting. Without --as-of, open tickets are measured to the latest timestamp in the
file. Timestamps: YYYY-MM-DD, YYYY-MM-DD HH:MM[:SS] or ISO 8601 with T and an offset (converted to UTC; times
without an offset are read as UTC).

Rules file (JSON, see references/triage-rules.json): "types", "urgent" and "priorities", each with a "value".
The shipped rules are a made-up example set; the script says so when it uses them.
Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: id created first_response resolved priority subject body customer status tags.

Exit codes: 0 = pass (no breach, no under-prioritised ticket),
            1 = fail (an SLA breach or an under-prioritised urgent ticket),
            2 = not verified (a ticket's SLA could not be measured: no priority, a priority with no target,
                an unreadable or impossible timestamp) or blocked (no file, no tickets, columns it cannot map,
                a bad rules file, an --out file that already exists). The last line printed is the result.
"""
import argparse
import csv
import datetime
import io
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "triage-rules.json"

ALIASES = {
    "id": ["id", "ticket_id", "ticket", "ticket_number", "ticket_no", "number", "key", "case_id", "case_number"],
    "created": ["created", "created_at", "created_on", "opened", "opened_at", "date_created", "submitted",
                "submitted_at", "created_time", "date"],
    "first_response": ["first_response", "first_response_at", "first_reply", "first_reply_at",
                       "first_responded_at", "responded_at", "first_response_time"],
    "resolved": ["resolved", "resolved_at", "closed", "closed_at", "solved", "solved_at", "date_closed",
                 "date_resolved"],
    "priority": ["priority", "severity", "prio", "urgency_level"],
    "subject": ["subject", "title", "summary"],
    "body": ["body", "description", "message", "text", "details", "comment", "content"],
    "customer": ["customer", "requester", "requester_email", "customer_email", "email", "account",
                 "organization", "organisation", "company", "user"],
    "status": ["status", "state"],
    "tags": ["tags", "labels", "tag"],
}
CANON = list(ALIASES)
HOUR = Decimal(3600)


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def stop(msg):
    print(f"blocked: {msg}")
    sys.exit(2)


def parse_time(text):
    """None when empty; ValueError when unreadable. Returns a naive UTC datetime."""
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    s2 = s.replace("Z", "+00:00").replace("z", "+00:00")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s2):
        s2 += "T00:00:00"
    s2 = re.sub(r"^(\d{4}-\d{2}-\d{2}) ", r"\1T", s2)
    try:
        dt = datetime.datetime.fromisoformat(s2)
    except ValueError:
        raise ValueError(repr(s))
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def hours(delta):
    secs = Decimal(int(delta.total_seconds()))
    return (secs / HOUR).quantize(Decimal("0.1"), ROUND_HALF_UP)


def over(delta, target):
    """True when delta is past target hours, compared on whole seconds, never on the rounded hours."""
    return Decimal(int(delta.total_seconds())) > target * HOUR


def shown(delta, target):
    """Hours for the report; two decimals when one decimal would round a breach down to the target."""
    h = hours(delta)
    if over(delta, target) and h <= target:
        h = (Decimal(int(delta.total_seconds())) / HOUR).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return h


def fmt_h(h):
    return f"{h.normalize():f}h" if h == h.to_integral_value() else f"{h}h"


def load_rules(path):
    try:
        data = json.loads(pathlib.Path(path).read_text())
    except FileNotFoundError:
        stop(f"rules file {path} does not exist")
    except (OSError, ValueError) as exc:
        stop(f"rules file {path} is not readable JSON ({exc})")
    try:
        types = data["types"]["value"]
        urgent = data["urgent"]["value"]
        prios = data["priorities"]["value"]
        if not isinstance(types, dict) or not isinstance(prios, list) or not prios:
            raise TypeError("types must be an object and priorities a non-empty list")
        order, lookup, targets = [], {}, {}
        for p in prios:
            name = str(p["name"]).strip().lower()
            order.append(name)
            for a in [name] + [str(x).strip().lower() for x in p.get("aliases", [])]:
                lookup[a] = name
            fr = p.get("first_response_hours")
            rs = p.get("resolution_hours")
            targets[name] = (Decimal(str(fr)) if fr not in (None, "") else None,
                             Decimal(str(rs)) if rs not in (None, "") else None)
        min_p = str(urgent.get("min_priority", "")).strip().lower()
        if min_p and min_p not in lookup:
            raise ValueError(f"urgent.min_priority {min_p!r} is not one of the priorities")
        min_p = lookup.get(min_p) if min_p else None
        kw = [str(k) for k in urgent.get("keywords", [])]
    except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
        stop(f"rules file {path} does not have the expected shape ({exc}); see references/triage-rules.json")
    verified = all(data.get(k, {}).get("verified") is True for k in ("types", "urgent", "priorities"))
    return {"types": {t: [str(k) for k in ks] for t, ks in types.items()}, "urgent": kw, "min_priority": min_p,
            "order": order, "lookup": lookup, "targets": targets, "verified": verified}


def pattern(words):
    if not words:
        return None
    alts = sorted((re.escape(w.strip().lower()) for w in words if w.strip()), key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9])(" + "|".join(alts) + r")(?![a-z0-9])")


def read_tickets(path):
    p = pathlib.Path(path)
    if not p.exists():
        stop(f"{path} does not exist")
    if p.is_dir():
        stop(f"{path} is a folder; give one .csv or .json export")
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    if p.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except ValueError as exc:
            stop(f"{path} is not readable JSON ({exc})")
        if isinstance(data, dict):
            data = data.get("tickets", data.get("data", data.get("results")))
        if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
            stop(f"{path}: expected a list of ticket objects or {{\"tickets\": [...]}}")
        rows = [{k: ("" if v is None else (", ".join(map(str, v)) if isinstance(v, list) else str(v)))
                 for k, v in r.items()} for r in data]
        headers = []
        for r in rows:
            for k in r:
                if k not in headers:
                    headers.append(k)
        return headers, rows
    rows = list(csv.DictReader(io.StringIO(text, newline="")))
    headers = list(rows[0].keys()) if rows else (next(csv.reader(io.StringIO(text, newline="")), []))
    return headers, rows


def map_columns(headers, overrides):
    found = {}
    by_norm = {norm(h): h for h in headers if h is not None}
    for canon, alts in ALIASES.items():
        for a in alts:
            if a in by_norm:
                found[canon] = by_norm[a]
                break
    for canon, header in overrides.items():
        if header not in headers:
            stop(f"--map {canon}={header}: no column named {header!r}; columns seen: {', '.join(headers)}")
        found[canon] = header
    return found


def subject_key(text):
    s = re.sub(r"#?\d+", "#", (text or "").lower())
    s = re.sub(r"^(re|fw|fwd)\s*:\s*", "", s.strip())
    return re.sub(r"[^a-z#]+", " ", s).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tickets", help="a .csv or .json ticket export")
    ap.add_argument("--rules", default=str(RULES_FILE), help="rules JSON (default: the example set in references/)")
    ap.add_argument("--as-of", help="time to measure open tickets to (default: latest timestamp in the file)")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER",
                    help="name the column for a canonical field; repeatable")
    ap.add_argument("--repeat-min", type=int, default=2, help="tickets with the same subject to count as a repeat")
    ap.add_argument("--out", help="write per-ticket tags to this NEW .csv file; refuses to overwrite")
    args = ap.parse_args()

    overrides = {}
    for m in args.map:
        if "=" not in m:
            stop(f"--map {m!r}: use canonical=header")
        k, v = m.split("=", 1)
        k = k.strip()
        if k not in CANON:
            stop(f"--map {k!r} is not a canonical name; use one of: {' '.join(CANON)}")
        overrides[k] = v.strip()
    if args.out and pathlib.Path(args.out).exists():
        stop(f"--out {args.out} already exists; pick a new file name")
    if args.repeat_min < 2:
        stop("--repeat-min must be 2 or more")

    rules = load_rules(args.rules)
    headers, rows = read_tickets(args.tickets)
    if not rows:
        stop(f"no tickets in {args.tickets}")
    col = map_columns(headers, overrides)
    missing = [c for c in ("id", "created") if c not in col]
    if missing:
        stop(f"no column for {', '.join(missing)}; columns seen: {', '.join(headers)}. "
             f"Name it with --map, e.g. --map {missing[0]}=\"<header>\"")
    if "subject" not in col and "body" not in col:
        stop(f"no subject or body column to tag from; columns seen: {', '.join(headers)}. Use --map subject=...")

    def get(row, canon):
        h = col.get(canon)
        return (row.get(h) or "").strip() if h else ""

    type_pats = [(t, pattern(ks)) for t, ks in rules["types"].items()]
    urgent_pat = pattern(rules["urgent"])
    rank = {name: i for i, name in enumerate(rules["order"])}

    as_of = None
    if args.as_of:
        try:
            as_of = parse_time(args.as_of)
        except ValueError:
            stop(f"--as-of {args.as_of!r} is not a readable time")
        as_of_note = f"--as-of {as_of:%Y-%m-%d %H:%M}"
    else:
        latest = None
        for r in rows:
            for c in ("created", "first_response", "resolved"):
                try:
                    t = parse_time(get(r, c))
                except ValueError:
                    t = None
                if t and (latest is None or t > latest):
                    latest = t
        as_of = latest
        as_of_note = f"latest timestamp in the file, {as_of:%Y-%m-%d %H:%M}" if as_of else "none"

    print(f"read {len(rows)} tickets from {args.tickets}")
    print("columns used: " + ", ".join(f"{k}={v!r}" for k, v in col.items()))
    print(f"rules: {args.rules}" + ("" if rules["verified"] else
          " (example values, not verified; pass --rules with your own types and SLA targets)"))
    print(f"open tickets measured to: {as_of_note}")

    fails, unverified, info, out_rows = [], [], [], []
    by_type, by_urgency = {}, {"urgent-words": 0, "none": 0}
    seen_ids, untagged = {}, []
    groups_cust, groups_subj = {}, {}
    measured = 0

    for i, r in enumerate(rows, start=2 if pathlib.Path(args.tickets).suffix.lower() != ".json" else 1):
        tid = get(r, "id") or f"row {i}"
        if tid in seen_ids:
            info.append(f"{tid}: id appears more than once (rows {seen_ids[tid]} and {i})")
        seen_ids.setdefault(tid, i)
        text = " ".join([get(r, "subject"), get(r, "body"), get(r, "tags")]).lower()
        types = [t for t, p in type_pats if p and p.search(text)]
        main_type = types[0] if types else "untagged"
        by_type[main_type] = by_type.get(main_type, 0) + 1
        if not types:
            untagged.append(tid)
        uw = urgent_pat.search(text) if urgent_pat else None
        by_urgency["urgent-words" if uw else "none"] += 1

        raw_p = get(r, "priority").lower()
        prio = rules["lookup"].get(raw_p)
        breaches = []
        if uw and rules["min_priority"] and prio and rank[prio] > rank[rules["min_priority"]]:
            fails.append(f"{tid}: under-prioritised: priority {raw_p} but the text says {uw.group(1)!r} "
                         f"(urgent words expect {rules['min_priority']} or above)")
            breaches.append("under-prioritised")

        fr_h = rs_h = None
        problems = []
        if "priority" not in col:
            problems.append("no priority column")
        elif not raw_p:
            problems.append("no priority")
        elif prio is None:
            problems.append(f"priority {raw_p!r} has no SLA target in the rules")
        try:
            created = parse_time(get(r, "created"))
            if created is None:
                problems.append("no created time")
        except ValueError as exc:
            created = None
            problems.append(f"unreadable created time {exc}")
        times = {}
        for c in ("first_response", "resolved"):
            try:
                times[c] = parse_time(get(r, c))
            except ValueError as exc:
                times[c] = "?"
                problems.append(f"unreadable {c.replace('_', ' ')} time {exc}")
        for c, t in times.items():
            if created and isinstance(t, datetime.datetime) and t < created:
                problems.append(f"{c.replace('_', ' ')} {t:%Y-%m-%d %H:%M} is before created {created:%Y-%m-%d %H:%M}")
                times[c] = "?"

        if problems:
            unverified.append(f"{tid}: SLA not measured: {'; '.join(problems)}")
        else:
            measured += 1
            fr_target, rs_target = rules["targets"][prio]
            status = get(r, "status").lower()
            closed_word = status in ("closed", "resolved", "solved", "done")
            fr, rs = times["first_response"], times["resolved"]
            if fr_target is not None:
                if fr is not None:
                    fr_h = shown(fr - created, fr_target)
                    if over(fr - created, fr_target):
                        fails.append(f"{tid}: first-response breach: {fmt_h(fr_h)} against {fmt_h(fr_target)} "
                                     f"for {prio}")
                        breaches.append("first-response")
                elif as_of and over(as_of - created, fr_target):
                    open_h = fmt_h(shown(as_of - created, fr_target))
                    fails.append(f"{tid}: first-response breach: no reply yet, {open_h} "
                                 f"open against {fmt_h(fr_target)} for {prio}")
                    breaches.append("first-response")
            if rs_target is not None:
                if rs is not None:
                    rs_h = shown(rs - created, rs_target)
                    if over(rs - created, rs_target):
                        fails.append(f"{tid}: resolution breach: {fmt_h(rs_h)} against {fmt_h(rs_target)} for {prio}")
                        breaches.append("resolution")
                elif closed_word:
                    unverified.append(f"{tid}: status {status} but no resolved time; resolution not measured")
                elif as_of and over(as_of - created, rs_target):
                    open_h = fmt_h(shown(as_of - created, rs_target))
                    fails.append(f"{tid}: resolution breach: still open, {open_h} "
                                 f"against {fmt_h(rs_target)} for {prio}")
                    breaches.append("resolution")

        cust = get(r, "customer").lower()
        if cust and main_type != "untagged":
            groups_cust.setdefault((cust, main_type), []).append(tid)
        sk = subject_key(get(r, "subject"))
        if sk:
            groups_subj.setdefault(sk, []).append(tid)
        out_rows.append({"id": tid, "type": main_type, "all_types": " ".join(types),
                         "urgent_word": uw.group(1) if uw else "", "priority": prio or raw_p,
                         "first_response_hours": "" if fr_h is None else str(fr_h),
                         "resolution_hours": "" if rs_h is None else str(rs_h), "breaches": " ".join(breaches)})

    repeats_c = [(k, v) for k, v in groups_cust.items() if len(v) >= 2]
    repeats_s = [(k, v) for k, v in groups_subj.items() if len(v) >= args.repeat_min]

    print("by type: " + ", ".join(f"{t} {n}" for t, n in sorted(by_type.items(), key=lambda x: (-x[1], x[0]))))
    print(f"urgent words: {by_urgency['urgent-words']} ticket(s); none: {by_urgency['none']}")
    print(f"SLA measured on {measured} of {len(rows)} tickets (calendar hours; business hours and paused time "
          f"not modelled)")
    if untagged:
        print(f"untagged (no type keyword matched): {len(untagged)}: {', '.join(untagged)}")
    print(f"repeat issues: {len(repeats_c)} customer+type group(s), {len(repeats_s)} repeated subject(s)")
    for (cust, t), ids in sorted(repeats_c, key=lambda x: (-len(x[1]), x[0])):
        print(f"REPEAT {cust} / {t}: {len(ids)} tickets ({', '.join(ids)})")
    for sk, ids in sorted(repeats_s, key=lambda x: (-len(x[1]), x[0])):
        print(f"REPEAT subject \"{sk}\": {len(ids)} tickets ({', '.join(ids)})")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in info:
        print(f"INFO {x}")

    if args.out:
        outp = pathlib.Path(args.out)
        try:
            with open(outp, "x", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(out_rows[0].keys()))
                w.writeheader()
                w.writerows(out_rows)
        except FileExistsError:
            stop(f"--out {args.out} already exists; pick a new file name")
        except OSError as exc:
            stop(f"could not write --out {args.out} ({exc})")
        print(f"wrote tags for {len(out_rows)} tickets to {outp} (new file)")

    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} ticket(s) could not be measured; those are not a pass")
        return 2
    print(f"RESULT pass: {len(rows)} tickets tagged, no SLA breach, no under-prioritised ticket")
    return 0


if __name__ == "__main__":
    sys.exit(main())
