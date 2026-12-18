#!/usr/bin/env python3
"""Check a terms of service file against a section checklist and the pricing and refund rules in use. Read-only.

  terms_check.py terms.md --pricing pricing.json
  terms_check.py terms.txt --pricing pricing.json --checklist my-sections.json
  terms_check.py terms.html --sections-only                 sections only; pricing is not checked
  terms_check.py terms.md --pricing pricing.json --report .mstack/terms-check.json   (new file; never overwritten)

What it checks:
  sections      every entry in the checklist (default references/required-sections.json) is a heading in the terms.
                Found only as a phrase in the body: a warning. Found nowhere: a failure.
  refund        pricing "refund_window_days": N. The terms state an N-day refund window ("within 14 days of
                purchase", "30-day money-back guarantee"). A different number, a "no refunds" line with no window,
                or no window at all fails. 0 means no refunds: a promised window in the terms fails.
  trial         pricing "trial_days": N. The terms state an N-day trial. A different length or none fails.
                0 means no trial: an N-day trial in the terms fails.
  cancellation  pricing "cancellation": "end_of_period" or "immediate". A sentence about cancelling says the
                opposite: fails. No sentence says either: not verified.
  prices        amounts with a currency in sentences about prices, plans or billing periods match a plan price in
                the pricing file, in the same currency and billing interval. Sentences on liability, damages,
                indemnity or penalties are skipped. Plans the terms never price are listed for information.
A key left out of the pricing file is not checked, and the output says so.

Pricing file (JSON):
  {"currency": "USD", "refund_window_days": 14, "trial_days": 7, "cancellation": "end_of_period",
   "plans": [{"name": "Pro", "price": "12.00", "currency": "USD", "interval": "month"}]}
  interval is month or year; a plan's currency defaults to the top-level currency. Prices are read as Decimal.

Checklist file (JSON): a list of {"id", "label", "match": [regex, ...]}, or {"checklist": {"value": [...]}}.
Patterns are case-insensitive regular expressions matched against headings, then body text.

The terms are read as text: .md, .txt or .html (tags are stripped). Export .docx or .pdf to text first.
Matching is by phrase patterns, not by understanding: it does not say whether the terms are lawful, fair or
enforceable anywhere. Not legal advice; a qualified person signs off.

Exit codes: 0 = pass, 1 = fail (a missing section, a refund, trial, cancellation, price or currency mismatch),
            2 = not verified (no pricing file, cancellation wording not found, an unreadable price)
                or blocked (no terms file, an empty file, an unreadable pricing or checklist file).
The last line printed is the result.
"""
import argparse
import html
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
REFS = HERE.parent / "references"

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "twenty": 20,
         "twenty-one": 21, "thirty": 30, "forty-five": 45, "sixty": 60, "ninety": 90}
NUM = r"(\d{1,3}|" + "|".join(sorted((re.escape(w) for w in WORDS), key=len, reverse=True)) + r")"
NUM_PAREN = NUM + r"(?:\s*\(\d{1,3}\))?"

REFUND_PATTERNS = [
    re.compile(NUM_PAREN + r"[- ](?:calendar[- ])?days?[- ](?:full[- ]|no[- ]questions[- ]asked[- ])?(?:refund|money[- ]back)", re.I),
    re.compile(r"(?:refund|money[- ]back)[^.]{0,80}?\bwithin\s+" + NUM_PAREN + r"\s+(?:calendar\s+)?days\s+(?:of|from|after)", re.I),
    re.compile(r"\bwithin\s+" + NUM_PAREN + r"\s+(?:calendar\s+)?days\s+(?:of|from|after)\b[^.]{0,80}?\b(?:refund|money[- ]back)", re.I),
]
NO_REFUND = re.compile(r"\b(no refunds?|non-?refundable|not\s+(?:be\s+)?refundable|(?:do|does|will)\s+not\s+"
                       r"(?:offer|give|provide|issue)\s+(?:any\s+)?refunds?)\b", re.I)
TRIAL_PATTERNS = [
    re.compile(NUM_PAREN + r"[- ](?:calendar[- ])?days?[- ](?:long[- ])?(?:free[- ])?trial", re.I),
    re.compile(r"trial\s+(?:period\s+)?(?:of|lasts|lasting|for|is)\s+" + NUM_PAREN + r"\s+(?:calendar\s+)?days", re.I),
]
END_OF_PERIOD = re.compile(r"end of (?:the |your |each |that )?(?:current |then[- ]current )?(?:billing |subscription "
                           r"|paid )?(?:period|cycle|term|month|year)", re.I)
IMMEDIATE = re.compile(r"\b(immediately|with immediate effect|effective immediately|at once)\b", re.I)
MONTH = re.compile(r"(/\s?mo(?:nth)?\b|\bper month\b|\ba month\b|\bmonthly\b|\beach month\b|\bevery month\b)", re.I)
YEAR = re.compile(r"(/\s?y(?:ea)?r\b|\bper year\b|\ba year\b|\bannually\b|\byearly\b|\bper annum\b|\beach year\b|"
                  r"\bevery year\b|\bannual\b)", re.I)
PRICE_WORDS = re.compile(r"\b(price[sd]?|costs?|fees?|subscription|billed|charged?|plans?|pay)\b", re.I)
SKIP_WORDS = re.compile(r"(liab|damages|indemn|penalt)", re.I)


def emit(line):
    print(line)


def load_json(path, what):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, f"{what} {path} does not exist"
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"{what} {path} is not readable JSON ({exc})"


def read_terms(path):
    p = pathlib.Path(path)
    if not p.exists():
        return None, f"terms file {p} does not exist"
    if p.is_dir():
        return None, f"{p} is a folder; give the terms file itself"
    if p.suffix.lower() in (".docx", ".pdf", ".doc", ".odt", ".rtf"):
        return None, f"{p.name} is {p.suffix}; export it to .md or .txt first"
    try:
        text = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None, f"{p} is not UTF-8 text"
    if p.suffix.lower() in (".html", ".htm"):
        text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
        text = re.sub(r"(?i)<h[1-6][^>]*>", "\n# ", text)
        text = re.sub(r"(?i)</h[1-6]>|<br\s*/?>|</p>|</li>|</div>", "\n", text)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    if not text.strip():
        return None, f"terms file {p} is empty"
    return text, None


def split_headings(text):
    heads, body = [], []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^#{1,6}\s+(.*)$", line)
        if m:
            heads.append(m.group(1).strip())
            continue
        m = re.match(r"^(?:section\s+)?\d+(?:\.\d+)*[.)]?\s+(.{2,80})$", line, re.I)
        if m and not m.group(1).rstrip().endswith((".", ",", ";", ":")) and len(m.group(1).split()) <= 8:
            heads.append(m.group(1).strip())
            continue
        if re.match(r"^\*\*[^*]{2,80}\*\*$", line) or (line.isupper() and 2 <= len(line) <= 80):
            heads.append(line.strip("*").strip())
            continue
        body.append(line)
    return heads, "\n".join(body)


HEAD_MARK = "\x00"


def sentences(text):
    """Sentences in order. A heading line becomes a marker so a sentence is never joined with one from the next
    section; the marker is dropped by every check (it contains no words)."""
    flat = re.sub(r"^#{1,6}\s+.*$", HEAD_MARK, text, flags=re.M)
    parts = re.split(r"(?<=[.!?])\s+|\n+", flat)
    return [s.strip() for s in parts if s.strip()]


def to_int(token):
    token = token.lower()
    return int(token) if token.isdigit() else WORDS.get(token)


def amount(text):
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


def load_checklist(path):
    data, err = load_json(path, "checklist")
    if err:
        return None, None, err
    version = None
    if isinstance(data, dict):
        block = data.get("checklist", data)
        version = block.get("version") if isinstance(block, dict) else None
        data = block.get("value") if isinstance(block, dict) else block
    if not isinstance(data, list) or not data:
        return None, None, f"checklist {path} has no list of sections"
    out = []
    for i, item in enumerate(data, 1):
        if not isinstance(item, dict) or not item.get("match"):
            return None, None, f"checklist entry {i} needs a match list"
        try:
            pats = [re.compile(p, re.I) for p in item["match"]]
        except re.error as exc:
            return None, None, f"checklist entry {item.get('id', i)} has a bad pattern ({exc})"
        out.append((item.get("id", f"entry-{i}"), item.get("label", item.get("id", f"entry {i}")), pats))
    return out, version, None


def check_sections(checklist, heads, body, fails, warns, oks):
    for sid, label, pats in checklist:
        hit = next((h for h in heads if any(p.search(h) for p in pats)), None)
        if hit:
            oks.append(f"section {label}: heading \"{hit}\"")
        elif any(p.search(body) for p in pats):
            warns.append(f"section {label} ({sid}): no heading; the phrase appears only in body text")
        else:
            fails.append(f"section {label} ({sid}): not found as a heading or in the text")


def check_refund(pricing, sents, fails, oks, notes):
    if "refund_window_days" not in pricing:
        notes.append("refund window: not in the pricing file, not checked")
        return
    want = pricing["refund_window_days"]
    if isinstance(want, bool) or not isinstance(want, int) or want < 0:
        fails.append(f"refund window: pricing value {want!r} is not a whole number of days")
        return
    found, no_refund = [], []
    for s in sents:
        for pat in REFUND_PATTERNS:
            for m in pat.finditer(s):
                n = to_int(m.group(1))
                if n is not None:
                    found.append((n, s))
        if NO_REFUND.search(s):
            no_refund.append(s)
    found = list(dict.fromkeys(found))
    days = sorted({n for n, _ in found})
    if want == 0:
        if days:
            fails.append(f"refund window: pricing says no refunds, terms promise {days[0]} days: \"{found[0][1][:120]}\"")
        else:
            oks.append("refund window: no refunds in pricing; terms promise no refund window")
        return
    wrong = [(n, s) for n, s in found if n != want]
    for n, s in wrong:
        fails.append(f"refund window: terms say {n} days, pricing says {want}: \"{s[:120]}\"")
    if not found:
        if no_refund:
            fails.append(f"refund window: pricing offers {want} days, terms say no refunds: \"{no_refund[0][:120]}\"")
        else:
            fails.append(f"refund window: pricing offers {want} days, the terms state no refund window")
    elif not wrong:
        oks.append(f"refund window: {want} days in terms and pricing")


def check_trial(pricing, sents, fails, oks, notes):
    if "trial_days" not in pricing:
        notes.append("trial: not in the pricing file, not checked")
        return
    want = pricing["trial_days"]
    if isinstance(want, bool) or not isinstance(want, int) or want < 0:
        fails.append(f"trial: pricing value {want!r} is not a whole number of days")
        return
    found = []
    for s in sents:
        for pat in TRIAL_PATTERNS:
            for m in pat.finditer(s):
                n = to_int(m.group(1))
                if n is not None:
                    found.append((n, s))
    found = list(dict.fromkeys(found))
    if want == 0:
        if found:
            fails.append(f"trial: pricing has no trial, terms offer {found[0][0]} days: \"{found[0][1][:120]}\"")
        else:
            oks.append("trial: none in pricing, none in terms")
        return
    wrong = [(n, s) for n, s in found if n != want]
    for n, s in wrong:
        fails.append(f"trial: terms say {n} days, pricing says {want}: \"{s[:120]}\"")
    if not found:
        fails.append(f"trial: pricing offers {want} days, the terms state no trial length")
    elif not wrong:
        oks.append(f"trial: {want} days in terms and pricing")


def check_cancellation(pricing, sents, fails, oks, notes, unverified):
    if "cancellation" not in pricing:
        notes.append("cancellation: not in the pricing file, not checked")
        return
    want = str(pricing["cancellation"]).strip().lower()
    if want not in ("end_of_period", "immediate"):
        fails.append(f"cancellation: pricing value {want!r} is not end_of_period or immediate")
        return
    cancel = [f"{s} {sents[i + 1]}" if i + 1 < len(sents) and sents[i + 1] != HEAD_MARK
              and s.endswith((".", "!", "?")) else s
              for i, s in enumerate(sents) if re.search(r"cancel", s, re.I)]
    end = [s for s in cancel if END_OF_PERIOD.search(s)]
    now = [s for s in cancel if IMMEDIATE.search(s) and not END_OF_PERIOD.search(s)]
    mine, other = (end, now) if want == "end_of_period" else (now, end)
    label = want.replace("_", " ")
    for s in other:
        fails.append(f"cancellation: pricing says {label}, terms say otherwise: \"{s[:120]}\"")
    if not other:
        if mine:
            oks.append(f"cancellation: {label} in terms and pricing")
        else:
            unverified.append(f"cancellation: no sentence about cancelling says {label} or the opposite")


def check_prices(pricing, sents, symbols, codes, dollar, fails, oks, notes, unverified):
    plans = pricing.get("plans")
    if not plans:
        notes.append("prices: no plans in the pricing file, not checked")
        return
    default_ccy = str(pricing.get("currency", "")).upper() or None
    table = []
    for i, p in enumerate(plans, 1):
        name = str(p.get("name", f"plan {i}"))
        price = amount(str(p.get("price", "")))
        ccy = str(p.get("currency") or default_ccy or "").upper() or None
        interval = (str(p.get("interval", "")).lower() or None)
        if interval in ("monthly", "mo"):
            interval = "month"
        if interval in ("yearly", "annual", "annually", "yr"):
            interval = "year"
        if price is None:
            unverified.append(f"prices: plan {name} has an unreadable price {p.get('price')!r}")
            continue
        table.append((name, price, ccy, interval))
        if ccy:
            codes.add(ccy)
    if not table:
        return
    syms = dict(symbols)
    if dollar:
        syms["$"] = dollar.upper()
    sym_re = "|".join(re.escape(s) for s in sorted(syms, key=len, reverse=True))
    code_re = "|".join(sorted(codes))
    num = r"(\d[\d,]*(?:\.\d{1,2})?)"
    pat = re.compile(rf"(?:({sym_re})\s?{num}(?:\s?({code_re})\b)?|\b({code_re})\s?{num}|{num}\s?({code_re})\b)")
    seen_plans, skipped, checked = set(), 0, 0
    for s in sents:
        hits = list(pat.finditer(s))
        if not hits:
            continue
        named = [t for t in table if re.search(rf"\b{re.escape(t[0])}\b", s, re.I)]
        if not (named or MONTH.search(s) or YEAR.search(s) or PRICE_WORDS.search(s)):
            continue
        if SKIP_WORDS.search(s):
            skipped += len(hits)
            continue
        is_m, is_y = bool(MONTH.search(s)), bool(YEAR.search(s))
        interval = "month" if is_m and not is_y else "year" if is_y and not is_m else None
        cands = named or table
        for m in hits:
            sym, n1, c1, c2, n2, n3, c3 = m.groups()
            value = amount(n1 or n2 or n3)
            ccy = (c1 or c2 or c3 or syms.get(sym, "")).upper()
            if value is None:
                continue
            checked += 1
            shown = f"{value} {ccy}"
            same = [t for t in cands if t[1] == value]
            exact = [t for t in same if t[2] in (None, ccy) and (interval is None or t[3] in (None, interval))]
            if exact:
                for t in exact:
                    seen_plans.add(t[0])
                oks.append(f"price {shown}: matches plan {', '.join(t[0] for t in exact)}")
                continue
            if any(t[2] not in (None, ccy) for t in same):
                t = next(t for t in same if t[2] not in (None, ccy))
                fails.append(f"price {shown}: plan {t[0]} is {t[1]} {t[2]} in pricing; terms state another currency: \"{s[:120]}\"")
            elif same:
                t = same[0]
                fails.append(f"price {shown}: plan {t[0]} is billed per {t[3]} in pricing, terms say per {interval}: \"{s[:120]}\"")
            elif named:
                for t in named:
                    seen_plans.add(t[0])
                want = "; ".join(f"{t[0]} {t[1]} {t[2] or ''} per {t[3] or '?'}".replace("  ", " ") for t in named)
                fails.append(f"price {shown}: not the pricing file's price ({want}): \"{s[:120]}\"")
            else:
                fails.append(f"price {shown}: in the terms but not in the pricing file: \"{s[:120]}\"")
    if skipped:
        notes.append(f"prices: {skipped} amount(s) in liability, damages, indemnity or penalty sentences skipped")
    if checked == 0:
        notes.append("prices: the terms state no prices (fine if they point to a pricing page)")
    for t in table:
        if t[0] not in seen_plans and checked:
            notes.append(f"prices: plan {t[0]} ({t[1]} {t[2] or ''}) is not priced in the terms")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("terms", help="terms of service as .md, .txt or .html")
    ap.add_argument("--pricing", help="pricing and refund rules as JSON (see above)")
    ap.add_argument("--checklist", default=str(REFS / "required-sections.json"), help="section checklist JSON")
    ap.add_argument("--sections-only", action="store_true", help="check sections only; pricing is not part of the result")
    ap.add_argument("--dollar", help="currency a bare $ means in these terms (default USD)")
    ap.add_argument("--report", help="write findings as JSON to this NEW file (refuses to overwrite)")
    args = ap.parse_args()

    if args.report and pathlib.Path(args.report).exists():
        emit(f"blocked: report file {args.report} already exists; pick a new name")
        return 2
    text, err = read_terms(args.terms)
    if err:
        emit(f"blocked: {err}")
        return 2
    checklist, version, err = load_checklist(args.checklist)
    if err:
        emit(f"blocked: {err}")
        return 2
    pricing = None
    if args.pricing:
        pricing, err = load_json(args.pricing, "pricing file")
        if err:
            emit(f"blocked: {err}")
            return 2
        if not isinstance(pricing, dict):
            emit(f"blocked: pricing file {args.pricing} is not a JSON object")
            return 2
    refs, err = load_json(REFS / "currency-symbols.json", "currency reference")
    if err:
        emit(f"blocked: {err}")
        return 2
    symbols = refs["symbols"]["value"]
    codes = set(refs["codes"]["value"])

    heads, body = split_headings(text)
    marked = sentences(text)
    sents = [x for x in marked if x != HEAD_MARK]
    fails, warns, oks, notes, unverified = [], [], [], [], []
    emit(f"terms: {args.terms} ({len(heads)} headings, {len(sents)} sentences)")
    emit(f"checklist: {args.checklist} (version {version or 'not stated'}, {len(checklist)} sections; "
         "an example set to replace with your own, not a legal standard)")
    check_sections(checklist, heads, body, fails, warns, oks)
    if pricing is not None:
        emit(f"pricing: {args.pricing}")
        check_refund(pricing, sents, fails, oks, notes)
        check_trial(pricing, sents, fails, oks, notes)
        check_cancellation(pricing, marked, fails, oks, notes, unverified)
        check_prices(pricing, sents, symbols, codes, args.dollar, fails, oks, notes, unverified)
    elif args.sections_only:
        notes.append("pricing: --sections-only, refund, trial, cancellation and prices not checked")
    else:
        unverified.append("pricing: no --pricing file, so refund window, trial, cancellation and prices were not checked")
    emit("reference data is unverified mstack example data (verified: false); a bare $ is read as "
         f"{(args.dollar or 'USD').upper()}")

    for line in oks:
        emit(f"OK   {line}")
    for line in notes:
        emit(f"NOTE {line}")
    for line in warns:
        emit(f"WARN {line}")
    for line in unverified:
        emit(f"NOT VERIFIED {line}")
    for line in fails:
        emit(f"FAIL {line}")
    emit("Phrase matching only; not legal advice. A qualified person signs off on the terms.")

    if args.report:
        out = pathlib.Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "x", encoding="utf-8") as fh:
            json.dump({"terms": args.terms, "pricing": args.pricing, "checklist_version": version, "ok": oks,
                       "notes": notes, "warnings": warns, "not_verified": unverified, "fail": fails}, fh, indent=2)
        emit(f"report written to {out}")

    if fails:
        emit(f"RESULT fail: {len(fails)} problem(s): " + "; ".join(f.split(':')[0] for f in fails[:4]))
        return 1
    if unverified:
        emit(f"RESULT not verified: {'; '.join(u.split(':')[0] for u in unverified)}")
        return 2
    emit(f"RESULT pass: {len(checklist)} sections found" + (", pricing rules match" if pricing is not None else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
