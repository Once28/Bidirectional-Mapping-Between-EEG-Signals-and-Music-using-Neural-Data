#!/usr/bin/env python3
"""Check a rights and licences list (CSV) for expiry, stale in-use flags, clashing exclusive grants and unlicensed use. Read-only.

  rights_expiry_check.py rights.csv --usage usage.csv
  rights_expiry_check.py rights.csv --usage usage.csv --days 60 --as-of 2026-12-10
  rights_expiry_check.py rights.csv --usage usage.csv --groups groups.json
  rights_expiry_check.py rights.csv --map asset="Title" --map end="Licence expiry"

Rights CSV: one row per grant, with columns for asset, territory, media, start, end and exclusive; optional
licensee, licence id and an in-use or status column. Usage CSV (--usage): one row per place an asset is used,
with asset and optionally territory, media and date (date defaults to --as-of).

What it checks:
  dates        every grant has a readable start and end, and does not end before it starts
  expiring     grants that end within --days of --as-of (listed; they fail only with --fail-on-expiring)
  expired      grants that ended before --as-of but whose in-use or status column still says in use
               (a warning, not a failure, when a later grant covers the same asset, territory and media)
  exclusive    two grants for the same asset whose territories, media and dates overlap, where at least one
               is exclusive and the licensees differ (or are not given); same licensee is a warning
  unlicensed   each usage row: no grant at all for the asset, or no grant that covers its territory, media
               and date
Territory and media cells may hold several values split by ; , or |. WORLD, ALL and * mean everything (see
references/rights-rules.json). --groups names territory groups, such as {"DACH": ["DE", "AT", "CH"]}.
Exclusions ("World excl. US") are not parsed; such rows are reported as not verified.

It checks the terms written in your list against each other and against the date. It does not read contracts
and does not know copyright law in any country. Not legal advice; a rights manager or lawyer signs off.

Exit codes: 0 = pass, 1 = fail (an expired grant marked in use, a clashing exclusive grant, unlicensed use,
            a grant that ends before it starts, or expiring grants with --fail-on-expiring),
            2 = not verified (an unreadable date or flag, no usage list, an exclusion it cannot parse)
                or blocked (no file, no rows, columns it cannot map). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "rights-rules.json"

ALIASES = {
    "asset": ["asset", "asset_id", "title", "work", "content", "isbn", "isrc", "track", "product", "item"],
    "territory": ["territory", "territories", "region", "regions", "country", "countries", "market"],
    "media": ["media", "medium", "rights", "right", "channel", "platform", "format", "media_rights"],
    "start": ["start", "start_date", "from", "valid_from", "licence_start", "license_start", "term_start", "begins"],
    "end": ["end", "end_date", "to", "valid_to", "expiry", "expires", "expiry_date", "expiration", "licence_end",
            "license_end", "term_end", "until"],
    "exclusive": ["exclusive", "exclusivity", "is_exclusive", "excl"],
    "licensee": ["licensee", "licencee", "partner", "grantee", "licensed_to", "holder", "distributor"],
    "licence_id": ["licence_id", "license_id", "licence", "license", "contract", "contract_id", "deal_id", "id"],
    "in_use": ["in_use", "status", "active", "live", "used", "in_use_flag"],
}
USAGE_ALIASES = {
    "asset": ALIASES["asset"],
    "territory": ALIASES["territory"],
    "media": ALIASES["media"],
    "date": ["date", "used_on", "use_date", "publish_date", "air_date", "release_date", "on_sale", "as_of"],
}
DEFAULTS = {
    "warn_days": 90,
    "world_territory": ["WORLD", "WORLDWIDE", "WW", "ALL", "*", "GLOBAL"],
    "all_media": ["ALL", "ALL MEDIA", "*", "ANY"],
    "open_end": ["PERPETUAL", "PERPETUITY", "IN PERPETUITY", "NO END", "OPEN"],
    "in_use_yes": ["YES", "Y", "TRUE", "1", "LIVE", "IN USE", "ACTIVE", "PUBLISHED", "ON SALE", "AVAILABLE"],
    "in_use_no": ["NO", "N", "FALSE", "0", "EXPIRED", "WITHDRAWN", "INACTIVE", "ENDED", "TAKEN DOWN", "OFF SALE",
                  "NOT IN USE", "ARCHIVED"],
    "exclusive_yes": ["YES", "Y", "TRUE", "1", "EXCLUSIVE", "SOLE"],
    "exclusive_no": ["NO", "N", "FALSE", "0", "NON-EXCLUSIVE", "NONEXCLUSIVE", "NON EXCLUSIVE"],
}
ALL = "*"
FAR_PAST, FAR_FUTURE = datetime.date.min, datetime.date.max


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def up(text):
    return re.sub(r"\s+", " ", (text or "").strip().upper())


def load_rules():
    rules = dict(DEFAULTS)
    try:
        data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
        for k in DEFAULTS:
            if isinstance(data.get(k), dict) and "value" in data[k]:
                rules[k] = data[k]["value"]
    except (OSError, ValueError):
        pass
    for k, v in rules.items():
        if isinstance(v, list):
            rules[k] = {up(x) for x in v}
    return rules


def load_groups(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    table = data.get("groups", data) if isinstance(data, dict) else {}
    groups = {}
    for name, val in table.items():
        if isinstance(val, dict):
            val = val.get("value", val.get("members"))
        if isinstance(val, list):
            groups[up(name)] = {up(x) for x in val}
    return groups


def map_headers(headers, mapping, aliases):
    found = {}
    normed = {norm(h): h for h in headers}
    for canon, actual in mapping.items():
        if canon not in aliases:
            continue
        if actual in headers:
            found[canon] = actual
        elif norm(actual) in normed:
            found[canon] = normed[norm(actual)]
    for canon, names in aliases.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    return found


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        return reader.fieldnames or [], list(reader)


def split_cell(text):
    return [up(p) for p in re.split(r"[;,|]", text or "") if p.strip()]


def territories(text, rules, groups):
    """Set of territory codes, {ALL} for world; None when empty; raises ValueError for an exclusion."""
    if re.search(r"\b(EXCL|EXCLUDING|EXCEPT|EX\.)", up(text)):
        raise ValueError(f"territory '{text}' has an exclusion")
    out = set()
    for part in split_cell(text):
        if part in rules["world_territory"]:
            return {ALL}
        out |= groups.get(part, {part})
    return out or None


def media_set(text, rules):
    out = set()
    for part in split_cell(text):
        if part in rules["all_media"]:
            return {ALL}
        out.add(part)
    return out or None


def overlaps(a, b):
    return ALL in a or ALL in b or bool(a & b)


def covers(grant_set, used_set):
    return ALL in grant_set or (ALL not in used_set and used_set <= grant_set)


def parse_date(text, fmt):
    text = (text or "").strip()
    if not text:
        return None
    try:
        return datetime.datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text, fmt).date()
    except ValueError:
        raise ValueError(text)


class Grant:
    def __init__(self, row_no, asset):
        self.row, self.asset = row_no, asset
        self.key = up(asset)
        self.terr = self.media = self.start = self.end = None
        self.exclusive = None   # True, False or None (unknown)
        self.licensee = self.lid = ""
        self.in_use = None      # True, False or None (no column / unknown)
        self.ok = True          # usable for coverage and overlap checks

    def label(self):
        bits = [f"row {self.row}"]
        if self.lid:
            bits.append(self.lid)
        if self.licensee:
            bits.append(self.licensee)
        return " ".join(bits)


def fmt_end(d):
    return "no end" if d == FAR_FUTURE else str(d)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("rights", help="CSV of rights and licences, one row per grant")
    p.add_argument("--usage", help="CSV of where assets are used (asset, territory, media, date)")
    p.add_argument("--days", type=int, help="list grants ending within this many days (default from references, 90)")
    p.add_argument("--as-of", help="the date to check against (default today), YYYY-MM-DD")
    p.add_argument("--groups", help="JSON file of territory groups, e.g. {\"DACH\": [\"DE\", \"AT\", \"CH\"]}")
    p.add_argument("--fail-on-expiring", action="store_true", help="count grants ending within --days as failures")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER",
                   help="name a rights column (repeatable); canonical names: " + " ".join(ALIASES))
    p.add_argument("--usage-map", action="append", default=[], metavar="CANON=HEADER",
                   help="name a usage column (repeatable); canonical names: " + " ".join(USAGE_ALIASES))
    p.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the dates (default %%Y-%%m-%%d)")
    args = p.parse_args()

    rules = load_rules()
    days = args.days if args.days is not None else int(rules["warn_days"])
    if days < 0:
        print("blocked: --days cannot be negative")
        return 2
    try:
        as_of = datetime.date.fromisoformat(args.as_of) if args.as_of else datetime.date.today()
    except ValueError:
        print(f"blocked: --as-of {args.as_of!r} is not YYYY-MM-DD")
        return 2
    maps = {}
    for flag, items, aliases in (("--map", args.map, ALIASES), ("--usage-map", args.usage_map, USAGE_ALIASES)):
        m = {}
        for item in items:
            if "=" not in item:
                print(f"blocked: {flag} {item!r} is not CANON=HEADER")
                return 2
            k, v = (s.strip() for s in item.split("=", 1))
            if k not in aliases:
                print(f"blocked: {flag} {k!r} is not a canonical name; use one of: {', '.join(aliases)}")
                return 2
            m[k] = v
        maps[flag] = m
    groups = {}
    if args.groups:
        try:
            groups = load_groups(args.groups)
        except (OSError, ValueError, AttributeError) as exc:
            print(f"blocked: cannot read the groups file {args.groups}: {exc}")
            return 2

    src = pathlib.Path(args.rights)
    if not src.is_file():
        print(f"blocked: {src} does not exist or is not a file")
        return 2
    try:
        headers, rows = read_csv(src)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    cols = map_headers(headers, maps["--map"], ALIASES)
    need = [c for c in ("asset", "end") if c not in cols]
    if need:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no {' or '.join(need)} column found; name it with --map {need[0]}=<header>")
        return 2
    if not rows:
        print(f"blocked: no rows in {src}")
        return 2

    usage_rows, ucols = None, {}
    if args.usage:
        upath = pathlib.Path(args.usage)
        if not upath.is_file():
            print(f"blocked: usage file {upath} does not exist or is not a file")
            return 2
        try:
            uheaders, usage_rows = read_csv(upath)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read {upath}: {exc}")
            return 2
        ucols = map_headers(uheaders, maps["--usage-map"], USAGE_ALIASES)
        if "asset" not in ucols:
            print(f"usage columns seen: {', '.join(uheaders) or '(none)'}")
            print("blocked: no asset column in the usage file; name it with --usage-map asset=<header>")
            return 2

    print(f"rights check: {len(rows)} grants from {src}" + (f", {len(usage_rows)} usage rows from {args.usage}"
                                                           if usage_rows is not None else ""))
    print(f"as of {as_of}; expiring window {days} days; territory groups: {args.groups or 'none'}")
    print("columns used: " + ", ".join(f"{k}={v}" for k, v in cols.items()))
    fails, unverified, warns, expiring, info = [], [], [], [], []
    missing_cols = [c for c in ("territory", "media", "start", "exclusive") if c not in cols]
    if missing_cols:
        unverified.append(f"no {', '.join(missing_cols)} column, so clashing exclusive grants are not checked"
                          + ("" if "territory" in cols and "media" in cols else
                             " and usage is matched on asset and date only"))

    grants = []
    get = lambda row, c: (row.get(cols[c]) or "").strip() if c in cols else ""
    for i, row in enumerate(rows, 2):
        asset = get(row, "asset")
        if not asset:
            if any((v or "").strip() for v in row.values()):
                unverified.append(f"row {i}: no asset, so the row is not checked")
            continue
        g = Grant(i, asset)
        g.licensee, g.lid = get(row, "licensee"), get(row, "licence_id")
        tag = f"{asset} ({g.label()})"
        try:
            g.terr = territories(get(row, "territory"), rules, groups) if "territory" in cols else {ALL}
        except ValueError as exc:
            unverified.append(f"{tag}: {exc}; exclusions are not parsed, split it into rows")
            g.ok = False
        if g.ok and g.terr is None:
            unverified.append(f"{tag}: no territory")
            g.ok = False
        g.media = media_set(get(row, "media"), rules) if "media" in cols else {ALL}
        if g.media is None:
            unverified.append(f"{tag}: no media")
            g.ok = False
        try:
            g.start = parse_date(get(row, "start"), args.date_format) if "start" in cols else FAR_PAST
            if g.start is None:
                unverified.append(f"{tag}: no start date")
                g.ok = False
        except ValueError as exc:
            unverified.append(f"{tag}: unreadable start date '{exc}'")
            g.ok = False
        end_text = get(row, "end")
        if up(end_text) in rules["open_end"]:
            g.end = FAR_FUTURE
        else:
            try:
                g.end = parse_date(end_text, args.date_format)
                if g.end is None:
                    unverified.append(f"{tag}: no end date (write 'perpetual' if it has none)")
                    g.ok = False
            except ValueError as exc:
                unverified.append(f"{tag}: unreadable end date '{exc}'")
                g.ok = False
        ex = up(get(row, "exclusive"))
        if "exclusive" in cols:
            if ex in rules["exclusive_yes"]:
                g.exclusive = True
            elif ex in rules["exclusive_no"]:
                g.exclusive = False
            else:
                unverified.append(f"{tag}: exclusive value '{get(row, 'exclusive')}' is not yes or no")
        use = up(get(row, "in_use"))
        if "in_use" in cols and use:
            if use in rules["in_use_yes"]:
                g.in_use = True
            elif use in rules["in_use_no"]:
                g.in_use = False
            else:
                warns.append(f"{tag}: in-use value '{get(row, 'in_use')}' is not understood; read as unknown")
        if g.start and g.end and g.start != FAR_PAST and g.end < g.start:
            fails.append(f"{tag}: ends {g.end}, before it starts {g.start}")
            g.ok = False
        grants.append(g)

    by_asset = {}
    for g in grants:
        by_asset.setdefault(g.key, []).append(g)

    # --- expiring and expired ---
    horizon = as_of + datetime.timedelta(days=days)
    for g in grants:
        if g.end is None or not g.ok:
            continue
        tag = f"{g.asset} ({g.label()})"
        if as_of <= g.end <= horizon:
            left = (g.end - as_of).days
            line = f"{tag}: ends {g.end}, in {left} day(s)" + (", still marked in use" if g.in_use else "")
            (fails if args.fail_on_expiring else expiring).append(line)
        elif g.end < as_of and g.in_use:
            later = [h for h in by_asset[g.key] if h is not g and h.ok and h.start <= as_of <= h.end
                     and covers(h.terr, g.terr) and covers(h.media, g.media)]
            if later:
                warns.append(f"{tag}: ended {g.end} but still marked in use; {later[0].label()} covers it now, "
                             "so update the old row")
            else:
                fails.append(f"{tag}: ended {g.end} ({(as_of - g.end).days} days ago) but is still marked in use")
    if "in_use" not in cols and usage_rows is None:
        unverified.append("expired grants still in use: no in-use or status column and no --usage list")

    # --- clashing exclusive grants ---
    if not missing_cols:
        for key, items in by_asset.items():
            usable = [g for g in items if g.ok]
            for a_i, a in enumerate(usable):
                for b in usable[a_i + 1:]:
                    if not (a.exclusive or b.exclusive):
                        continue
                    if not (overlaps(a.terr, b.terr) and overlaps(a.media, b.media)):
                        continue
                    if a.end < b.start or b.end < a.start:
                        continue
                    lo, hi = max(a.start, b.start), min(a.end, b.end)
                    kind = "two exclusive grants" if a.exclusive and b.exclusive else \
                        "an exclusive grant and another grant"
                    shared_t = "all territories" if ALL in a.terr and ALL in b.terr else \
                        ", ".join(sorted((a.terr if ALL in b.terr else b.terr if ALL in a.terr else a.terr & b.terr)))
                    shared_m = "all media" if ALL in a.media and ALL in b.media else \
                        ", ".join(sorted((a.media if ALL in b.media else b.media if ALL in a.media else a.media & b.media)))
                    line = (f"{a.asset}: {kind} overlap in {shared_t} / {shared_m} from {lo} to {fmt_end(hi)}: "
                            f"{a.label()} and {b.label()}")
                    if a.licensee and b.licensee and up(a.licensee) == up(b.licensee):
                        warns.append(line + " (same licensee; a renewal that overlaps?)")
                    else:
                        fails.append(line)

    # --- usage against grants ---
    if usage_rows is None:
        unverified.append("assets used without a licence: no --usage list given")
    else:
        uget = lambda row, c: (row.get(ucols[c]) or "").strip() if c in ucols else ""
        checked = 0
        for i, row in enumerate(usage_rows, 2):
            asset = uget(row, "asset")
            if not asset:
                continue
            checked += 1
            tag = f"usage row {i} {asset}"
            try:
                when = parse_date(uget(row, "date"), args.date_format) or as_of
            except ValueError as exc:
                unverified.append(f"{tag}: unreadable date '{exc}'")
                continue
            try:
                ut = territories(uget(row, "territory"), rules, groups) if "territory" in ucols else None
            except ValueError as exc:
                unverified.append(f"{tag}: {exc}")
                continue
            um = media_set(uget(row, "media"), rules) if "media" in ucols else None
            where = " / ".join(x for x in (uget(row, "territory"), uget(row, "media")) if x) or "any territory and media"
            cands = by_asset.get(up(asset), [])
            if not cands:
                fails.append(f"{tag}: used ({where}, {when}) with no licence on the list for this asset")
                continue
            good = [g for g in cands if g.ok]
            hit = [g for g in good if g.start <= when <= g.end and (ut is None or covers(g.terr, ut))
                   and (um is None or covers(g.media, um))]
            if hit:
                continue
            if len(good) < len(cands):
                unverified.append(f"{tag}: no readable grant covers {where} on {when}; "
                                  f"{len(cands) - len(good)} grant(s) for it could not be read")
                continue
            reasons = []
            in_place = [g for g in good if (ut is None or covers(g.terr, ut)) and (um is None or covers(g.media, um))]
            if in_place:
                ends = max(g.end for g in in_place)
                starts = min(g.start for g in in_place)
                reasons.append(f"its grant for that territory and media ended {ends}" if when > ends
                               else f"its grant for that territory and media starts {starts}" if when < starts
                               else "no grant for that territory and media is in force on that date")
            elif ut is not None and not any(covers(g.terr, ut) for g in good):
                reasons.append(f"no grant covers territory {uget(row, 'territory')}")
            else:
                reasons.append(f"no grant covers media {uget(row, 'media')} in that territory")
            fails.append(f"{tag}: used ({where}, {when}) outside its licence: {'; '.join(reasons)}")
        info.append(f"usage rows checked: {checked}")
        if "territory" not in ucols or "media" not in ucols:
            warns.append("usage list has no territory or media column; usage was matched on asset and date only")

    clean = sum(1 for g in grants if g.ok)
    print(f"grants read in full: {clean} of {len(grants)}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in expiring:
        print(f"EXPIRING {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: checks the terms written in this list only; it does not read contracts or apply copyright law. "
          "Not legal advice.")
    tail = f", {len(expiring)} expiring within {days} days" if expiring else ""
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else "") + tail)
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked" + tail)
        return 2
    print(f"RESULT pass: {len(grants)} grants, no expired grant in use, no clashing exclusive grant, "
          f"no unlicensed use{tail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
