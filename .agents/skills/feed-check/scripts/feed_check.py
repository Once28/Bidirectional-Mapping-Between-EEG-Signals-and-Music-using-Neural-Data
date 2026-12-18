#!/usr/bin/env python3
"""Check a product feed (CSV, TSV or XML) against one channel's rules: required fields, value formats and length limits. Read-only.

  feed_check.py products.csv --channel google           Google Merchant Center subset
  feed_check.py feed.xml --channel meta                 Meta catalog subset (RSS or Atom XML, or CSV)
  feed_check.py feed.tsv --channel marketplace          the EXAMPLE marketplace set (made up)
  feed_check.py feed.csv --rules my-marketplace.json    your own rule set, same shape as one channel
  feed_check.py feed.csv --channel google --currency EUR --map image_link="Image URL"

What it checks, per item:
  required    every required field of the rule set is present and not empty
  unique      ids (and any other field the rule set names) appear once
  price       "<number> <ISO 4217 code>", e.g. "15.00 USD"; number above zero; one currency if --currency
  sale_price  same format as price, same currency, below the price
  availability, condition   one of the values the rule set allows (case-insensitive)
  gtin        8, 12, 13 or 14 digits with a correct check digit
  links       link and image_link are absolute http(s) URLs with a host and no spaces
  lengths     character limits per field from the rule set
Recommended fields that are missing are warnings. A currency code not in the reference list is not verified.
It does not fetch the links or images: whether they load is not checked (use link-check for that).

The rule sets live in references/channels.json. They are dated subsets written from memory (verified false),
not the full official specifications. The 'marketplace' set is a made-up example to replace.

Columns are matched by name: lower case, spaces and dashes to underscores, a "g:" prefix dropped.
--map field=header (repeatable) names a column the script missed. XML items are <item> or <entry> elements;
child element names are matched the same way, and an Atom <link href="..."> is read from its href.

Exit codes: 0 = pass, 1 = fail (a missing required field, a bad format, a duplicate, a value over a limit),
            2 = not verified (an unknown currency code) or blocked (no feed, unreadable file, no items,
                unknown channel, bad rules file). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
CHANNELS_FILE = HERE.parent / "references" / "channels.json"
PRICE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s+([A-Za-z]{3})\s*$")
URL = re.compile(r"^https?://[^\s/?#]+\.[^\s/?#]+(?:[/?#]\S*)?$", re.I)
LIMIT_SHOWN = 60


def norm(name):
    name = name.strip().lower()
    if name.startswith("g:"):
        name = name[2:]
    return re.sub(r"[\s\-]+", "_", name)


def val(entry, default=None):
    if isinstance(entry, dict) and "value" in entry:
        return entry["value"]
    return default if entry is None else entry


def done(code, line):
    print(line)
    return code


def gtin_ok(text):
    if not text.isdigit() or len(text) not in (8, 12, 13, 14):
        return False
    digits = [int(c) for c in text]
    body, check = digits[:-1], digits[-1]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def read_csv(path, mapping):
    raw = path.read_text(encoding="utf-8-sig")
    first = raw.splitlines()[0] if raw.strip() else ""
    delim = "\t" if path.suffix.lower() in (".tsv", ".txt") or ("\t" in first and "," not in first) else ","
    reader = csv.reader(raw.splitlines(), delimiter=delim)
    rows = list(reader)
    if not rows:
        return [], []
    header = rows[0]
    rename = {h: norm(h) for h in header}
    for field, col in mapping.items():
        if col not in header:
            raise ValueError(f"--map {field}={col}: no column named {col!r}; columns seen: {', '.join(header)}")
        rename[col] = field
    items = []
    for n, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        item = {}
        for h, c in zip(header, row):
            item[rename[h]] = c.strip()
        items.append((f"row {n}", item))
    return items, [rename[h] for h in header]


def local(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag.split(":")[-1]


def read_xml(path, mapping):
    raw = path.read_bytes()
    if b"<!ENTITY" in raw or b"<!DOCTYPE" in raw:
        raise ValueError("the XML declares a DOCTYPE or entities; remove them (feeds do not need them)")
    root = ET.fromstring(raw)
    back = {norm(col): field for field, col in mapping.items()}
    items, seen = [], []
    for n, el in enumerate((e for e in root.iter() if local(e.tag) in ("item", "entry")), start=1):
        item = {}
        for child in el:
            name = norm(local(child.tag))
            name = back.get(name, name)
            text = (child.text or "").strip() or child.attrib.get("href", "").strip()
            if name not in item or not item[name]:
                item[name] = text
            if name not in seen:
                seen.append(name)
        items.append((f"item {n}", item))
    return items, seen


def load_rules(args):
    if args.rules:
        if not args.rules.is_file():
            raise ValueError(f"rules file {args.rules} does not exist")
        data = json.loads(args.rules.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"rules file {args.rules} is not a JSON object shaped like one channel")
        for key in ("required", "recommended", "availability", "condition", "unique", "currencies"):
            if key in data and not isinstance(val(data[key]), list):
                raise ValueError(f"rules file {args.rules}: {key} must be a list (or {{\"value\": [...]}})")
        if "max_length" in data and not isinstance(val(data["max_length"]), dict):
            raise ValueError(f"rules file {args.rules}: max_length must be an object of field: limit")
        label = val(data.get("label"), str(args.rules))
        return f"custom ({label})", data, data.get("checked", "unknown"), data.get("verified", False)
    data = json.loads(CHANNELS_FILE.read_text(encoding="utf-8"))
    chans = data["channels"]
    if args.channel not in chans:
        raise ValueError(f"unknown channel {args.channel!r}; known: {', '.join(chans)} (or pass --rules)")
    rules = dict(chans[args.channel])
    rules.setdefault("currencies", data.get("currencies"))
    return f"{args.channel} ({rules.get('label', '')})", rules, data.get("checked"), data.get("verified", False)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("feed", type=pathlib.Path, help="the feed file: .csv, .tsv, .txt or .xml")
    ap.add_argument("--channel", default=None, help="google, meta or marketplace")
    ap.add_argument("--rules", type=pathlib.Path, help="your own rule set (JSON, shape of one channel)")
    ap.add_argument("--currency", help="the one currency every price is expected in, e.g. USD")
    ap.add_argument("--map", action="append", default=[], metavar="field=column",
                    help="name the column (or XML element) holding a field; repeatable")
    args = ap.parse_args()

    if not args.channel and not args.rules:
        return done(2, "blocked: say which channel the feed is for: --channel google, meta or marketplace, "
                       "or --rules your-rules.json")
    mapping = {}
    for m in args.map:
        if "=" not in m:
            return done(2, f"blocked: --map {m!r} is not field=column")
        k, v = m.split("=", 1)
        mapping[norm(k)] = v.strip()
    try:
        name, rules, checked, verified = load_rules(args)
    except (ValueError, KeyError) as exc:
        return done(2, f"blocked: {exc}")
    if not args.feed.is_file():
        return done(2, f"blocked: feed {args.feed} does not exist")
    try:
        if args.feed.suffix.lower() == ".xml" or args.feed.read_bytes()[:200].lstrip().startswith(b"<"):
            items, fields = read_xml(args.feed, mapping)
        else:
            items, fields = read_csv(args.feed, mapping)
    except ET.ParseError as exc:
        return done(2, f"blocked: the XML does not parse ({exc})")
    except UnicodeDecodeError:
        return done(2, "blocked: the feed is not UTF-8 text; export it as UTF-8")
    except ValueError as exc:
        return done(2, f"blocked: {exc}")
    if not items:
        return done(2, f"blocked: no items found in {args.feed}")

    required = list(val(rules.get("required"), []))
    recommended = list(val(rules.get("recommended"), []))
    limits = dict(val(rules.get("max_length"), {}))
    avail = [a.lower() for a in val(rules.get("availability"), [])]
    cond = [c.lower() for c in val(rules.get("condition"), [])]
    unique = list(val(rules.get("unique"), ["id"]))
    currencies = set(val(rules.get("currencies"), []) or [])
    want_ccy = args.currency.upper() if args.currency else None

    print(f"feed: {args.feed} ({len(items)} items)")
    print(f"rules: {name}; checked {checked}; "
          + ("verified in the primary source" if verified else "NOT verified in the primary source: confirm the "
             "values against the channel's current specification"))
    print(f"required: {', '.join(required)}")
    absent = [f for f in required if f not in fields]
    if absent:
        print(f"columns missing for required fields: {', '.join(absent)} (columns seen: {', '.join(fields)})")

    fails, unverified, warns = [], [], []
    by_rule = {}

    def fail(where, item, rule, msg):
        ident = item.get("id") or "(no id)"
        fails.append(f"FAIL {ident} ({where}) {rule}: {msg}")
        by_rule[rule] = by_rule.get(rule, 0) + 1

    def price_of(where, item, field):
        text = item.get(field, "")
        m = PRICE.match(text)
        if not m:
            hint = "has no currency code" if re.match(r"^\s*[\d.,]+\s*$", text) else "is not '<number> <currency>'"
            fail(where, item, field, f"{text!r} {hint}, e.g. '15.00 USD'")
            return None
        amount, ccy = Decimal(m.group(1)), m.group(2).upper()
        if amount <= 0:
            fail(where, item, field, f"{text!r} is not above zero")
        if want_ccy and ccy != want_ccy:
            fail(where, item, field, f"currency {ccy}, expected {want_ccy}")
        elif currencies and ccy not in currencies:
            unverified.append(f"NOT VERIFIED {item.get('id') or '(no id)'} ({where}) {field}: currency {ccy} "
                              "is not in the reference list; add it if it is a real ISO 4217 code")
        return amount, ccy

    seen = {u: {} for u in unique}
    bad_items = set()
    for where, item in items:
        before = len(fails)
        for f in required:
            if not item.get(f, "").strip():
                fail(where, item, f, "required field is missing or empty")
        for f in recommended:
            if not item.get(f, "").strip():
                warns.append(f"WARN {item.get('id') or '(no id)'} ({where}) {f}: recommended field is empty")
        for u in unique:
            v = item.get(u, "").strip()
            if v:
                seen[u].setdefault(v, []).append(where)
        price = price_of(where, item, "price") if item.get("price", "").strip() else None
        if item.get("sale_price", "").strip():
            sale = price_of(where, item, "sale_price")
            if sale and price:
                if sale[1] != price[1]:
                    fail(where, item, "sale_price", f"currency {sale[1]} differs from the price's {price[1]}")
                elif sale[0] >= price[0]:
                    fail(where, item, "sale_price", f"{sale[0]} is not below the price {price[0]}")
        a = item.get("availability", "").strip()
        if a and avail and a.lower() not in avail:
            fail(where, item, "availability", f"{a!r} is not one of: {', '.join(val(rules.get('availability')))}")
        c = item.get("condition", "").strip()
        if c and cond and c.lower() not in cond:
            fail(where, item, "condition", f"{c!r} is not one of: {', '.join(val(rules.get('condition')))}")
        g = item.get("gtin", "").strip()
        if g and not gtin_ok(g):
            why = "wrong check digit" if g.isdigit() and len(g) in (8, 12, 13, 14) else "not 8, 12, 13 or 14 digits"
            fail(where, item, "gtin", f"{g!r}: {why}")
        for f in ("link", "image_link", "mobile_link"):
            u = item.get(f, "").strip()
            if u and not URL.match(u):
                fail(where, item, f, f"{u!r} is not an absolute http(s) URL with a host and no spaces")
        for f, lim in limits.items():
            v = item.get(f, "")
            if len(v) > int(lim):
                fail(where, item, f, f"{len(v)} characters, limit {lim}")
        if len(fails) > before:
            bad_items.add(where)

    for u, values in seen.items():
        for v, places in values.items():
            if len(places) > 1:
                fails.append(f"FAIL {u} {v!r} is used {len(places)} times ({', '.join(places)})")
                by_rule[f"duplicate {u}"] = by_rule.get(f"duplicate {u}", 0) + 1
                bad_items.update(places)

    for line in fails[:LIMIT_SHOWN]:
        print(line)
    if len(fails) > LIMIT_SHOWN:
        print(f"... {len(fails) - LIMIT_SHOWN} more failures not shown")
    for line in unverified[:LIMIT_SHOWN]:
        print(line)
    for line in warns[:LIMIT_SHOWN]:
        print(line)
    print("not checked: whether links and images load (no network); rules outside this subset")
    ok = len(items) - len(bad_items)
    print(f"items: {ok} of {len(items)} with no failure; {len(warns)} warnings")
    if fails:
        summary = ", ".join(f"{k} {n}" for k, n in sorted(by_rule.items()))
        return done(1, f"RESULT fail: {len(fails)} problems in {len(bad_items)} items ({summary})")
    if unverified:
        return done(2, f"RESULT not verified: {len(unverified)} values could not be checked (unknown currency code)")
    return done(0, f"RESULT pass: {len(items)} items meet the {name.split(' ')[0]} rules checked")


if __name__ == "__main__":
    sys.exit(main())
