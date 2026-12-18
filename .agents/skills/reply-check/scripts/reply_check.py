#!/usr/bin/env python3
"""Check saved support replies (macros, canned responses) for unfilled placeholders and promises outside a policy file. Read-only.

  reply_check.py replies/                         a folder of .txt, .md or .html replies, one per file
  reply_check.py macros.csv --policy policy.json  a CSV export: one row per reply (name and body columns)
  reply_check.py macros.json --policy policy.json a JSON export: a list of {"name", "body"} or {"name": "body"}
  reply_check.py replies/ --policy policy.json --allow ticket.requester.first_name --out report.json

What it checks, per reply:
  placeholders  fill-in text left in: [CUSTOMER NAME], [insert date], <order number>, {{order_id}}, {name},
                %FIRST_NAME%, XXX, TBD, TODO, "INSERT". Merge fields your help desk fills itself are allowed
                when named with --allow or in the policy's "allowed_fields" (both {{field}} and {field} forms)
  refund days   a sentence about a refund, return or money back that names more days than refund_days_max
  delivery      a sentence about delivery, arrival or shipping that promises fewer days than delivery_days_min
                ("tomorrow" and "next day" count as 1, "today" and "same day" as 0, 24 hours as 1;
                the words count only when the sentence names no day span)
  discount      a sentence about a discount, coupon or "% off" that offers more than discount_percent_max
  compensation  a sentence about a credit, voucher, gift card, goodwill or compensation that names an amount
                above compensation_max (in compensation_currency)
  banned        any phrase listed in banned_phrases (whole words, any case)

Policy file (JSON), your own; references/policy-example.json shows the format. Each rule is a plain value or
{"value": ...}:
  {"refund_days_max": 30, "delivery_days_min": 3, "discount_percent_max": 15,
   "compensation_max": "25.00", "compensation_currency": "USD",
   "banned_phrases": ["guarantee", "never happen again"], "allowed_fields": ["ticket.requester.first_name"]}
Without a policy only placeholders are checked; a reply that names refund days, a delivery time, a discount
or an amount is then not verified for that rule. The same holds for a rule the policy leaves out, and for an
amount in a currency the policy does not name. Amounts use Decimal.

It checks the words of the replies against the numbers in your policy file. It does not judge whether the
policy itself is fair or lawful (consumer refund rights differ by country). Not legal advice.

--out writes a JSON report to a NEW file; it refuses to overwrite one.

Exit codes: 0 = pass, 1 = fail (a placeholder, a promise outside policy, a banned phrase),
            2 = not verified (a promise with no rule to check it against) or blocked (no replies found,
                an unreadable policy, a path that does not exist). The last line printed is the result.
"""
import argparse
import csv
import html
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

TEXT_EXT = {".txt", ".md", ".markdown", ".html", ".htm"}
NAME_COLS = ["name", "title", "macro", "macro_name", "subject", "id", "reply", "template"]
BODY_COLS = ["body", "text", "content", "message", "reply_body", "response", "template_body", "comment"]
RULES = ["refund_days_max", "delivery_days_min", "discount_percent_max", "compensation_max", "banned_phrases"]

WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
         "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14, "fifteen": 15, "twenty": 20,
         "thirty": 30, "forty": 40, "forty-five": 45, "sixty": 60, "ninety": 90}
NUM = r"(\d+(?:\.\d+)?|" + "|".join(sorted(WORDS, key=len, reverse=True)) + r")"
SPAN = re.compile(NUM + r"(?:\s*(?:-|to|–|or)\s*" + NUM + r")?\s*(?:business\s+|working\s+|calendar\s+)?"
                  r"(days?|weeks?|hours?|months?)\b", re.I)
REFUND_WORDS = re.compile(r"\b(refund\w*|return\w*|money back|reimburs\w*)\b", re.I)
DELIVERY_WORDS = re.compile(r"\b(deliver\w*|arriv\w*|ship\w*|dispatch\w*|courier|reach you)\b", re.I)
FAST_WORDS = [(re.compile(r"\b(same[- ]day|today)\b", re.I), 0),
              (re.compile(r"\b(next[- ]day|tomorrow|overnight)\b", re.I), 1)]
DISCOUNT_WORDS = re.compile(r"\b(discount\w*|coupon|promo\w*|off)\b", re.I)
PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per\s?cent\b)", re.I)
COMP_WORDS = re.compile(r"\b(credit\w*|voucher\w*|gift\s?card\w*|goodwill|compensat\w*|store credit)\b", re.I)
SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "¥": "JPY"}
AMOUNT = re.compile(r"(?:(US\$|A\$|C\$|[$€£₹¥])\s?(\d[\d,]*(?:\.\d+)?))|(?:(\d[\d,]*(?:\.\d+)?)\s?([A-Z]{3})\b)"
                    r"|(?:\b([A-Z]{3})\s?(\d[\d,]*(?:\.\d+)?))")
PLACEHOLDERS = [
    ("double-brace field", re.compile(r"\{\{\s*([^{}\n]{1,60}?)\s*\}\}")),
    ("brace field", re.compile(r"(?<!\{)\{\s*([A-Za-z_][\w.]{0,40})\s*\}(?!\})")),
    ("percent field", re.compile(r"%([A-Z][A-Z0-9_]{1,40})%")),
    ("bracket fill-in", re.compile(r"\[([^\[\]\n]{1,50})\](?!\()")),
    ("angle fill-in", re.compile(r"<([A-Za-z][A-Za-z0-9]*(?:[ _][A-Za-z0-9]+)+|[A-Z][A-Z0-9_]+)>")),
    ("marker", re.compile(r"\b(XXX+|TBD|TODO|FIXME|INSERT [A-Z ]{2,30}|LOREM IPSUM)\b")),
]
BRACKET_HINT = re.compile(r"(name|insert|date|number|amount|link|url|product|agent|order|customer|email|"
                          r"company|here|fill|address|time|price|plan)", re.I)


def emit(line):
    print(line)


def blocked(msg):
    emit(f"blocked: {msg}")
    return 2


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def to_days(text, unit):
    value = Decimal(WORDS[text.lower()]) if text.lower() in WORDS else Decimal(text)
    unit = unit.lower()
    if unit.startswith("week"):
        return value * 7
    if unit.startswith("hour"):
        return value / 24
    if unit.startswith("month"):
        return value * 30
    return value


def spans(sentence):
    """All (low, high) day spans named in a sentence."""
    out = []
    for m in SPAN.finditer(sentence):
        a = to_days(m.group(1), m.group(3))
        b = to_days(m.group(2), m.group(3)) if m.group(2) else a
        out.append((min(a, b), max(a, b), m.group(0)))
    return out


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def strip_html(text):
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</div>", "\n", text)
    text = re.sub(r"<[a-zA-Z/!][^<>]*>", " ", text)
    return html.unescape(text)


def load_replies(path, skip=()):
    """Return (list of (name, body), problem or None). Files in skip (the policy, the report) are not replies."""
    if path.is_dir():
        files = sorted(p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in TEXT_EXT)
        out = []
        for p in files:
            body = p.read_text(encoding="utf-8", errors="replace")
            if p.suffix.lower() in {".html", ".htm"}:
                body = strip_html(body)
            out.append((str(p.relative_to(path)), body))
        others = [p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in {".csv", ".json"}
                  and p.resolve() not in skip]
        for p in sorted(others):
            more, problem = load_replies(p)
            if problem:
                return [], problem
            out += [(f"{p.name}:{n}", b) for n, b in more]
        return out, None
    suffix = path.suffix.lower()
    if suffix in TEXT_EXT:
        body = path.read_text(encoding="utf-8", errors="replace")
        return [(path.name, strip_html(body) if suffix in {".html", ".htm"} else body)], None
    if suffix == ".csv":
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            head = reader.fieldnames or []
            normed = {norm(h): h for h in head}
            body_col = next((normed[c] for c in BODY_COLS if c in normed), None)
            name_col = next((normed[c] for c in NAME_COLS if c in normed and normed[c] != body_col), None)
            if not body_col:
                return [], f"no reply text column in {path.name}; columns seen: {', '.join(head) or 'none'} " \
                           f"(name one of: {', '.join(BODY_COLS)})"
            rows = list(reader)
        return [((r.get(name_col) or f"row {i + 2}") if name_col else f"row {i + 2}", r.get(body_col) or "")
                for i, r in enumerate(rows)], None
    if suffix == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            return [], f"{path.name} is not valid JSON ({exc})"
        if isinstance(data, dict) and isinstance(data.get("macros"), list):
            data = data["macros"]
        if isinstance(data, dict):
            return [(str(k), str(v)) for k, v in data.items() if isinstance(v, str)], None
        out = []
        for i, item in enumerate(data if isinstance(data, list) else []):
            if not isinstance(item, dict):
                continue
            keys = {norm(k): k for k in item}
            body_key = next((keys[c] for c in BODY_COLS if c in keys), None)
            name_key = next((keys[c] for c in NAME_COLS if c in keys and keys[c] != body_key), None)
            if body_key:
                out.append((str(item[name_key]) if name_key else f"item {i + 1}", str(item[body_key])))
        return out, None
    return [], f"{path.name}: not a folder, .txt, .md, .html, .csv or .json file"


def rule_value(policy, key):
    v = policy.get(key)
    if isinstance(v, dict) and "value" in v:
        v = v["value"]
    return v


def load_policy(path):
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"policy file {path} could not be read ({exc})"
    if not isinstance(raw, dict):
        return None, "policy file is not a JSON object"
    pol = {}
    try:
        for key in ["refund_days_max", "delivery_days_min", "discount_percent_max", "compensation_max"]:
            v = rule_value(raw, key)
            if v is not None:
                pol[key] = Decimal(str(v).replace(",", "").strip().rstrip("%"))
    except InvalidOperation:
        return None, f"policy value for {key} is not a number: {rule_value(raw, key)!r}"
    cur = rule_value(raw, "compensation_currency")
    pol["compensation_currency"] = str(cur).upper() if cur else None
    for key in ["banned_phrases", "allowed_fields"]:
        v = rule_value(raw, key)
        if v is not None and not isinstance(v, list):
            return None, f"policy {key} is not a list"
        if v is not None:
            pol[key] = [str(x) for x in v]
    return pol, None


def amounts(sentence):
    out = []
    for m in AMOUNT.finditer(sentence):
        if m.group(1):
            sym, num = m.group(1), m.group(2)
            cur = {"US$": "USD", "A$": "AUD", "C$": "CAD"}.get(sym, SYMBOLS.get(sym))
        elif m.group(3):
            num, cur = m.group(3), m.group(4)
        else:
            cur, num = m.group(5), m.group(6)
        if cur in {"SLA", "FAQ", "API", "URL", "PDF", "ETA"}:
            continue
        try:
            out.append((Decimal(num.replace(",", "")), cur, m.group(0).strip()))
        except InvalidOperation:
            continue
    return out


def check_reply(name, body, pol, allowed):
    """Return (fails, unverified) lists of text."""
    fails, unv = [], []
    seen = set()
    for kind, rx in PLACEHOLDERS:
        for m in rx.finditer(body):
            inner = m.group(1).strip()
            if kind in {"double-brace field", "brace field"} and inner.lower() in allowed:
                continue
            if kind == "bracket fill-in" and not (inner.isupper() or BRACKET_HINT.search(inner) or "_" in inner):
                continue
            token = m.group(0)
            if token in seen:
                continue
            seen.add(token)
            fails.append(f"placeholder left in ({kind}): {token}")
    for s in sentences(body):
        quote = s if len(s) <= 110 else s[:107] + "..."
        if REFUND_WORDS.search(s):
            found = spans(s)
            if found:
                top = max(f[1] for f in found)
                if "refund_days_max" not in pol:
                    unv.append(f"refund days with no refund_days_max in the policy: \"{quote}\"")
                elif top > pol["refund_days_max"]:
                    fails.append(f"refund: {top.normalize():f} days, policy allows at most "
                                 f"{pol['refund_days_max'].normalize():f}: \"{quote}\"")
        if DELIVERY_WORDS.search(s) and not REFUND_WORDS.search(s):
            # "today"/"tomorrow" count only when the sentence names no day span: in "we dispatched it
            # today and it arrives in 3 to 5 days" the promise is the span, not the dispatch day.
            found = [f[0] for f in spans(s)] or [d for rx, d in FAST_WORDS if rx.search(s)]
            if found:
                low = min(Decimal(x) for x in found)
                if "delivery_days_min" not in pol:
                    unv.append(f"delivery time with no delivery_days_min in the policy: \"{quote}\"")
                elif low < pol["delivery_days_min"]:
                    fails.append(f"delivery: promises {low.normalize():f} days, policy allows no less than "
                                 f"{pol['delivery_days_min'].normalize():f}: \"{quote}\"")
        if DISCOUNT_WORDS.search(s):
            pcts = [Decimal(p) for p in PERCENT.findall(s)]
            if pcts:
                top = max(pcts)
                if "discount_percent_max" not in pol:
                    unv.append(f"discount with no discount_percent_max in the policy: \"{quote}\"")
                elif top > pol["discount_percent_max"]:
                    fails.append(f"discount: {top.normalize():f}%, policy allows at most "
                                 f"{pol['discount_percent_max'].normalize():f}%: \"{quote}\"")
        if COMP_WORDS.search(s):
            for value, cur, text in amounts(s):
                if "compensation_max" not in pol:
                    unv.append(f"compensation amount {text} with no compensation_max in the policy: \"{quote}\"")
                elif pol.get("compensation_currency") and cur != pol["compensation_currency"]:
                    unv.append(f"compensation amount {text} is in {cur}, the policy limit is in "
                               f"{pol['compensation_currency']}: \"{quote}\"")
                elif value > pol["compensation_max"]:
                    fails.append(f"compensation: {text}, policy allows at most {pol['compensation_max']:f} "
                                 f"{pol.get('compensation_currency') or ''}".rstrip() + f": \"{quote}\"")
    for phrase in pol.get("banned_phrases", []):
        rx = re.compile(r"(?<!\w)" + r"\s+".join(re.escape(w) for w in phrase.split()) + r"(?!\w)", re.I)
        m = rx.search(body)
        if m:
            fails.append(f"banned phrase: \"{m.group(0)}\"")
    return fails, unv


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("replies", type=pathlib.Path, help="folder of replies, or a .csv, .json, .txt, .md or .html file")
    ap.add_argument("--policy", type=pathlib.Path, help="your policy JSON (see references/policy-example.json)")
    ap.add_argument("--allow", action="append", default=[],
                    help="a merge field your help desk fills, e.g. ticket.requester.first_name (repeatable)")
    ap.add_argument("--out", type=pathlib.Path, help="write a JSON report to this NEW file")
    args = ap.parse_args()

    if not args.replies.exists():
        return blocked(f"{args.replies} does not exist")
    if args.out and args.out.exists():
        return blocked(f"{args.out} exists; reply_check.py never overwrites a file, pick a new name")
    pol = {}
    if args.policy:
        if not args.policy.exists():
            return blocked(f"policy file {args.policy} does not exist")
        pol, problem = load_policy(args.policy)
        if problem:
            return blocked(problem)
    skip = {p.resolve() for p in (args.policy, args.out) if p}
    replies, problem = load_replies(args.replies, skip)
    if problem:
        return blocked(problem)
    replies = [(n, b) for n, b in replies if b.strip()]
    if not replies:
        return blocked(f"no replies found in {args.replies} (looked for .txt, .md, .html, .csv, .json with text)")

    allowed = {a.strip().lower() for a in args.allow + pol.get("allowed_fields", [])}
    emit(f"Checked {len(replies)} replies from {args.replies}")
    if args.policy:
        have = [r for r in RULES if r in pol]
        missing = [r for r in RULES if r not in pol]
        emit(f"Policy {args.policy.name}: rules {', '.join(have) or 'none'}"
             + (f"; not in the policy: {', '.join(missing)}" if missing else ""))
    else:
        emit("No --policy given: placeholders checked; promises are not verified where a reply makes one")
    if allowed:
        emit(f"Merge fields allowed: {', '.join(sorted(allowed))}")

    report, n_fail, n_unv = [], 0, 0
    for name, body in replies:
        fails, unv = check_reply(name, body, pol, allowed)
        report.append({"reply": name, "fail": fails, "not_verified": unv})
        if fails:
            n_fail += 1
        elif unv:
            n_unv += 1
        for f in fails:
            emit(f"FAIL {name}: {f}")
        for u in unv:
            emit(f"NOT VERIFIED {name}: {u}")
    ok = len(replies) - n_fail - n_unv
    emit(f"{ok} of {len(replies)} replies clean, {n_fail} failing, {n_unv} not verified")
    emit("Checked against the numbers in the policy file only; not legal advice on refund or consumer rights.")

    if args.out:
        try:
            with open(args.out, "x", encoding="utf-8") as fh:
                json.dump({"replies": report}, fh, indent=2)
            emit(f"Report written to {args.out}")
        except FileExistsError:
            return blocked(f"{args.out} exists; reply_check.py never overwrites a file")

    if n_fail:
        emit(f"RESULT fail: {n_fail} of {len(replies)} replies have a placeholder or a promise outside policy")
        return 1
    if n_unv:
        emit(f"RESULT not verified: {n_unv} replies make a promise with no policy rule to check it against")
        return 2
    emit("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
