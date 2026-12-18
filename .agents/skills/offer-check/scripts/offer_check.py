#!/usr/bin/env python3
"""Check offer letters against your own salary bands and equity guideline. Read-only.

  offer_check.py offer.md --bands bands.json
  offer_check.py offers/ --bands bands.json --as-of 2026-12-10
  offer_check.py offer.json --bands bands.json --required my-fields.json

Input: one offer letter (.md, .txt or .json) or a folder of them. A JSON file holds one offer object or a list.
Markdown offers are read from "Label: value" lines, for example "- **Base salary:** USD 120,000 (one hundred
twenty thousand US dollars)". Labels are matched by common names (base salary, salary, level, grade, location,
start date, signing date, sign by, equity, stock options ...).

What it checks, per offer:
  fields   every field in references/required-fields.json (or --required) is present
  band     base salary is inside the band for the offer's level and location, in the band's currency
  equity   the grant is inside the guideline for the level (when the offer has equity)
  dates    the start date is after the signing date, and after --as-of (default today)
  words    every figure written both in numbers and in words agrees, for example "120,000 (one hundred twenty
           thousand)" or "Four thousand (4,000) options"; JSON keys ending in _words are compared with the key
           without the suffix. Words may use thousand, million, lakh and crore.

Bands file (JSON), your own: {"version": "...", "bands": [{"level": "L3", "location": "City", "value":
{"currency": "USD", "min": "100000", "max": "130000"}, "source": "...", "checked": "YYYY-MM-DD", "verified":
false}], "equity": [{"level": "L3", "value": {"unit": "options", "min": "0", "max": "4000"}, ...}]}.
A band with location "*" applies to any location with no band of its own. references/offer-policy.json shows
the format; its numbers are made up.

It checks the letter against the files you give it. It does not check employment law (minimum wage, pay
transparency, notice periods, visa rules). Not legal or employment advice; a qualified person signs off.

Exit codes: 0 = pass, 1 = fail (out of band, over the grant guideline, start not after signing or in the past,
            a missing field, words and numbers disagree),
            2 = not verified (no bands file, no band for a level and location, an unreadable amount or date)
                or blocked (no offers found, a path or bands file that cannot be read).
The last line printed is the result.
"""
import argparse
import datetime
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
REQUIRED_FILE = HERE.parent / "references" / "required-fields.json"

ALIASES = {
    "candidate": ["candidate", "candidate_name", "name", "employee", "employee_name", "to"],
    "title": ["title", "job_title", "role", "position"],
    "level": ["level", "grade", "job_level", "band", "job_grade"],
    "location": ["location", "work_location", "office", "city", "base_location"],
    "currency": ["currency", "ccy"],
    "base_salary": ["base_salary", "salary", "annual_salary", "base", "base_pay", "annual_base_salary",
                    "base_compensation", "annual_base"],
    "equity": ["equity", "stock_options", "options", "equity_grant", "rsus", "rsu", "shares", "stock"],
    "start_date": ["start_date", "start", "starting_date", "joining_date", "date_of_joining", "first_day"],
    "signing_date": ["signing_date", "sign_date", "signature_date", "date_signed", "sign_by", "accept_by",
                     "acceptance_date", "sign_by_date"],
}
SYMBOLS = {"€": "EUR", "£": "GBP", "₹": "INR"}
UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split(), 0)
        if w != "_"}
SCALES = {"thousand": 10 ** 3, "lakh": 10 ** 5, "lakhs": 10 ** 5, "lac": 10 ** 5, "million": 10 ** 6,
          "crore": 10 ** 7, "crores": 10 ** 7, "billion": 10 ** 9}
FILLER = set("and only us u.s. dollars dollar euros euro pounds pound sterling rupees rupee indian inr usd eur gbp "
             "per year annum annually a stock options option shares share rsus units".split())
NUMBER_WORDS = set(UNITS) | set(TENS) | set(SCALES) | {"hundred"}
DATE_FORMATS = ["%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%d/%m/%Y"]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def canon(label):
    n = norm(label)
    for c, names in ALIASES.items():
        if n in names:
            return c
    return None


def first_number(text):
    """First amount in text as Decimal; None if there is none. Accepts 120,000 / 120000.00 / 120k."""
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*([kK])?\b", str(text))
    if not m:
        return None
    try:
        value = Decimal(m.group(1).replace(",", ""))
    except InvalidOperation:
        return None
    return value * 1000 if m.group(2) else value


def currency_of(text):
    m = re.search(r"\b([A-Z]{3})\b", str(text))
    if m:
        return m.group(1)
    for sym, code in SYMBOLS.items():
        if sym in str(text):
            return code
    return None


def words_value(text):
    """English number words to an integer; None if any word is not a number word or filler."""
    words = [w for w in re.split(r"[\s\-,]+", str(text).lower().strip()) if w]
    total, current, seen = 0, 0, False
    for w in words:
        w = w.strip(".;:")
        if w in UNITS:
            current += UNITS[w]
        elif w in TENS:
            current += TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w in SCALES:
            total += (current or 1) * SCALES[w]
            current = 0
        elif w in FILLER or w == "":
            continue
        else:
            return None
        seen = seen or w in NUMBER_WORDS
    return Decimal(total + current) if seen else None


def word_pairs(text):
    """Yield (number text, words text) for figures written both ways around a pair of brackets."""
    for m in re.finditer(r"\(([^()]{1,120})\)", text):
        inside, before = m.group(1), text[:m.start()]
        num_inside = re.fullmatch(r"\s*(?:[A-Z]{3}|[$€£₹])?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:[A-Za-z ]{0,20})?", inside)
        if num_inside:
            tokens = re.split(r"\s+", before.rstrip())
            run = []
            for tok in reversed(tokens):
                t = tok.lower().strip(".,;:*-")
                if t in NUMBER_WORDS or t in FILLER:
                    run.insert(0, t)
                else:
                    break
            if any(t in NUMBER_WORDS for t in run):
                yield num_inside.group(1), " ".join(run)
            continue
        low = re.split(r"[\s\-,]+", inside.lower())
        if words_value(inside) is not None or any(t in SCALES or t == "hundred" for t in low):
            prev = re.search(r"(\d[\d,]*(?:\.\d+)?)(?:\s*[A-Za-z]+){0,3}\s*$", before)
            if prev:
                yield prev.group(1), inside


def parse_date(text):
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", str(text).strip())
    for fmt in DATE_FORMATS:
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    m = re.search(r"\d{4}-\d{2}-\d{2}", s)
    if m:
        try:
            return datetime.date.fromisoformat(m.group(0))
        except ValueError:
            return None
    return None


class Offer:
    def __init__(self, source):
        self.source = source
        self.fields = {}
        self.pairs = []  # (where, number text, words text)


def read_markdown(path):
    offer = Offer(path.name)
    text = path.read_text(encoding="utf-8")
    for line in text.splitlines():
        m = re.match(r"^\s*(?:[-*]\s+)?\**\s*([A-Za-z][A-Za-z /()'.-]{1,40}?)\s*\**\s*:\s*\**\s*(.+?)\s*$", line)
        if m:
            c = canon(re.sub(r"\(.*?\)", "", m.group(1)))
            if c and c not in offer.fields:
                offer.fields[c] = m.group(2).strip("* ")
    for num, words in word_pairs(text):
        offer.pairs.append(("text", num, words))
    return [offer]


def read_json(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else [data]
    offers = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"item {idx} is not an object")
        offer = Offer(path.name + (f" item {idx}" if len(items) > 1 else ""))
        for key, value in item.items():
            if isinstance(value, (dict, list)):
                continue
            if norm(key).endswith("_words"):
                base = key[: -len("_words")]
                base = base[:-1] if base.endswith("_") else base
                if base in item:
                    offer.pairs.append((key, str(item[base]), str(value)))
                continue
            c = canon(key)
            if c and c not in offer.fields and value is not None and str(value).strip() != "":
                offer.fields[c] = str(value).strip()
            if isinstance(value, str):
                for num, words in word_pairs(value):
                    offer.pairs.append((key, num, words))
        offers.append(offer)
    return offers


def load_bands(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("bands"), list):
        raise ValueError('expected {"bands": [...]}')
    if not isinstance(data.get("equity", []), list):
        raise ValueError('"equity" must be a list')
    for kind, entries, keys in (("band", data["bands"], ("min", "max")), ("equity", data.get("equity", []), ("max",))):
        for i, e in enumerate(entries):
            if not isinstance(e, dict) or not e.get("level") or not isinstance(e.get("value"), dict):
                raise ValueError(f"{kind} entry {i} needs a level and a value object")
            for k in keys + (("min",) if "min" in e["value"] else ()):
                try:
                    Decimal(str(e["value"].get(k)))
                except InvalidOperation:
                    raise ValueError(f"{kind} entry {i} ({e['level']}): {k} {e['value'].get(k)!r} is not a number")
    return data


def find_entry(entries, level, location):
    level_n = norm(level or "")
    loc_n = norm(re.sub(r"\(.*?\)", "", location or ""))
    fallback = None
    for e in entries or []:
        if norm(e.get("level", "")) != level_n:
            continue
        el = norm(e.get("location", "*")) if e.get("location", "*") != "*" else "*"
        if el == loc_n:
            return e
        if el == "*":
            fallback = e
    return fallback


def fmt(d):
    return f"{d:,.0f}" if d == d.to_integral() else f"{d:,.2f}"


def check_offer(offer, bands, required, as_of):
    fails, unverified, notes = [], [], []
    f = offer.fields
    if "currency" not in f and f.get("base_salary") and currency_of(f["base_salary"]):
        f["currency"] = currency_of(f["base_salary"])
    for name in required:
        if not f.get(name):
            fails.append(f"missing {name.replace('_', ' ')}")

    base = None
    if f.get("base_salary"):
        base = first_number(f["base_salary"])
        if base is None:
            unverified.append(f"unreadable base salary {f['base_salary']!r}")
    if bands is None:
        unverified.append("salary band not checked: no --bands file given")
    elif base is not None and f.get("level") and f.get("location"):
        band = find_entry(bands.get("bands"), f["level"], f["location"])
        if band is None:
            unverified.append(f"no band for level {f['level']} in {f['location']} in the bands file")
        else:
            v = band.get("value", {})
            lo, hi, bc = Decimal(str(v.get("min"))), Decimal(str(v.get("max"))), v.get("currency")
            where = f"{f['level']} / {band.get('location', '*')}"
            oc = f.get("currency")
            if bc and oc and oc.upper() != bc.upper():
                fails.append(f"currency {oc} does not match the band currency {bc} for {where}")
            elif base > hi:
                fails.append(f"base salary {fmt(base)} is above the band max {fmt(hi)} {bc or ''} for {where}")
            elif base < lo:
                fails.append(f"base salary {fmt(base)} is below the band min {fmt(lo)} {bc or ''} for {where}")
            else:
                notes.append(f"base salary {fmt(base)} inside {fmt(lo)}-{fmt(hi)} {bc or ''} for {where}")
            if band.get("verified") is False:
                notes.append(f"band {where} is marked verified false in the bands file")

    if f.get("equity") and bands is not None:
        eq = first_number(f["equity"])
        if eq is None:
            if not re.search(r"\b(none|nil|n/a|no equity)\b", f["equity"].lower()):
                unverified.append(f"unreadable equity {f['equity']!r}")
        else:
            g = find_entry(bands.get("equity"), f.get("level"), f.get("location"))
            if g is None:
                unverified.append(f"no equity guideline for level {f.get('level')}")
            else:
                v = g.get("value", {})
                unit = v.get("unit", "units")
                if "%" in f["equity"] and unit != "percent":
                    unverified.append(f"equity {f['equity']!r} is a percent but the guideline is in {unit}")
                else:
                    lo, hi = Decimal(str(v.get("min", "0"))), Decimal(str(v.get("max")))
                    if eq > hi:
                        fails.append(f"equity {fmt(eq)} {unit} is above the guideline max {fmt(hi)} for "
                                     f"{f.get('level')}")
                    elif eq < lo:
                        fails.append(f"equity {fmt(eq)} {unit} is below the guideline min {fmt(lo)} for "
                                     f"{f.get('level')}")
                    else:
                        notes.append(f"equity {fmt(eq)} {unit} inside {fmt(lo)}-{fmt(hi)}")

    start = sign = None
    for key in ("start_date", "signing_date"):
        if f.get(key):
            d = parse_date(f[key])
            if d is None:
                unverified.append(f"unreadable {key.replace('_', ' ')} {f[key]!r}")
            elif key == "start_date":
                start = d
            else:
                sign = d
    if start and sign and start <= sign:
        fails.append(f"start date {start} is not after the signing date {sign}")
    if start and start <= as_of:
        fails.append(f"start date {start} is not in the future on {as_of}")
    if sign and sign < as_of:
        notes.append(f"signing date {sign} is already past on {as_of}")

    for where, num, words in offer.pairs:
        n = first_number(num)
        w = words_value(words)
        if n is None or w is None:
            unverified.append(f"could not read figure {num!r} / {words!r} ({where})")
        elif n != w:
            fails.append(f"figure {num} and words {words.strip()!r} disagree: the words say {fmt(w)} ({where})")
        else:
            notes.append(f"{num} matches its words")
    return fails, unverified, notes


def collect(path):
    if path.is_dir():
        files = sorted(p for p in path.iterdir() if p.suffix.lower() in (".md", ".markdown", ".txt", ".json"))
    else:
        files = [path]
    offers, bad = [], []
    for p in files:
        try:
            offers += read_json(p) if p.suffix.lower() == ".json" else read_markdown(p)
        except (ValueError, OSError, UnicodeDecodeError) as exc:
            bad.append(f"{p.name}: {exc}")
    return offers, bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", type=pathlib.Path, help="an offer file (.md, .txt, .json) or a folder of them")
    ap.add_argument("--bands", help="your bands and equity guideline JSON file")
    ap.add_argument("--required", help="JSON file listing required fields (default references/required-fields.json)")
    ap.add_argument("--as-of", help="date for the 'start in the future' check, YYYY-MM-DD (default today)")
    args = ap.parse_args()

    if not args.path.exists():
        print(f"path {args.path} does not exist")
        print("blocked: give an offer file or a folder of offers")
        return 2
    try:
        as_of = datetime.date.fromisoformat(args.as_of) if args.as_of else datetime.date.today()
    except ValueError:
        print("blocked: --as-of is not a YYYY-MM-DD date")
        return 2
    try:
        req = json.loads(pathlib.Path(args.required or REQUIRED_FILE).read_text(encoding="utf-8"))
        required = req["fields"]["value"] if isinstance(req.get("fields"), dict) else req["fields"]
        bad_names = [r for r in required if r not in ALIASES]
        if bad_names:
            raise ValueError(f"unknown field names {bad_names}; known: {' '.join(ALIASES)}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"required-fields file could not be read: {exc}")
        print("blocked: fix the required-fields file")
        return 2
    bands = None
    if args.bands:
        try:
            bands = load_bands(args.bands)
        except (OSError, ValueError) as exc:
            print(f"bands file {args.bands} could not be read: {exc}")
            print("blocked: give a readable bands file")
            return 2

    offers, bad = collect(args.path)
    for b in bad:
        print(f"NOT VERIFIED unreadable file {b}")
    if not offers:
        print(f"blocked: no offers found in {args.path}")
        return 2

    if bands is not None:
        unver = sum(1 for e in bands.get("bands", []) + bands.get("equity", []) if e.get("verified") is not True)
        print(f"rule set: bands file {args.bands} (version {bands.get('version', 'not stated')}); "
              f"{unver} entries marked not verified")
    else:
        print("rule set: none given; salary bands and equity are not checked")
    print(f"required fields: {' '.join(required)}; dates checked as of {as_of}")
    print("checks the letter against your files only, not employment law; not legal advice")

    n_fail = n_unv = 0
    for offer in offers:
        fails, unverified, notes = check_offer(offer, bands, required, as_of)
        who = offer.fields.get("candidate") or "?"
        print(f"\n{offer.source} ({who}, {offer.fields.get('level', '?')}, {offer.fields.get('location', '?')})")
        for x in fails:
            print(f"  FAIL {offer.source}: {x}")
        for x in unverified:
            print(f"  NOT VERIFIED {offer.source}: {x}")
        for x in notes:
            print(f"  note {x}")
        n_fail += bool(fails)
        n_unv += bool(unverified) and not fails

    total = len(offers)
    print(f"\n{total} offers checked: {total - n_fail - n_unv} of {total} pass, {n_fail} fail, {n_unv} not verified")
    if n_fail:
        print(f"RESULT fail: {n_fail} of {total} offers have a failing check")
        return 1
    if n_unv or bad:
        print(f"RESULT not verified: {n_unv + len(bad)} offers or files could not be fully checked")
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
