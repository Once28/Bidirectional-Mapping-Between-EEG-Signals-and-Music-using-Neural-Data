#!/usr/bin/env python3
"""Check UTM tags on campaign links in a CSV, in documents, or in a folder of both. Read-only, no network.

  utm_check.py links.csv                         every URL in the link column(s) is a campaign link
  utm_check.py newsletter.md                     links found in .md .txt .html .htm documents
  utm_check.py campaign-folder/                  every .csv .md .txt .html .htm file below the folder
  utm_check.py links.csv --rules utm-rules.json  compare source and medium with your allowed lists
  utm_check.py links.csv --column "Final URL"    name the link column when the script does not find it

What it checks, per link:
  required    utm_source, utm_medium and utm_campaign present and not empty (list set in the rules file)
  duplicates  a utm_ parameter given twice in one link (other repeated parameters are a warning)
  casing      every utm_ value in the chosen casing: lower (default), upper or any (--casing)
  allowed     utm_source and utm_medium (and utm_campaign, if listed) in the allowed lists of --rules;
              compared ignoring case, so a casing slip is reported once, as casing
  spelling    across all links, one source, medium or campaign written more than one way
              (spring_sale, Spring-Sale and "spring sale" are one campaign spelled three ways)
  fragment    utm_ parameters after the # are a warning: many analytics tools read only the query string

Which links count: in a CSV, every URL in a link column is a campaign link, so an untagged one fails as
missing all three parameters. In documents, links with no utm_ parameter at all are listed for information
and not failed, unless --all-links is given.

Allowed values: without --rules, the allowed-values check cannot run and is reported as not verified.
--skip-allowed says you chose not to run it, and the run can pass. references/utm-rules.example.json
shows the format; its lists are made-up examples, not an official list.

Rules file (JSON): either the format of references/utm-rules.example.json, or a flat one:
  {"utm_source": ["google", "newsletter"], "utm_medium": ["cpc", "email"], "casing": "lower"}

Exit codes: 0 = pass, 1 = fail (a missing, duplicated, wrongly cased or not-allowed value, or one value
            spelled more than one way), 2 = not verified (no allowed list, a link that cannot be read)
            or blocked (path missing, no links found, no link column). The last line printed is the result.
"""
import argparse
import csv
import html
import json
import pathlib
import re
import sys
from collections import defaultdict
from urllib.parse import parse_qsl, urlsplit

HERE = pathlib.Path(__file__).resolve().parent
DEFAULTS_FILE = HERE.parent / "references" / "utm-rules.example.json"
DOC_EXT = {".md", ".markdown", ".txt", ".html", ".htm"}
LINK_COLUMNS = {"url", "link", "links", "landing_page", "landing_page_url", "final_url", "destination_url",
                "destination", "tracking_url", "campaign_url", "tagged_url", "href", "target_url"}
URL_RE = re.compile(r"https?://[^\s<>\"'`)\]}|]+", re.I)
SPELL_PARAMS = ["utm_source", "utm_medium", "utm_campaign"]


def norm_header(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def spelling_key(value):
    return re.sub(r"[\s_\-+.%]+", "", value.lower())


def entry_value(x):
    return x.get("value") if isinstance(x, dict) else x


def load_defaults():
    required, casing = list(SPELL_PARAMS), "lower"
    try:
        data = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))
        required = list(entry_value(data.get("required")) or required)
        casing = entry_value(data.get("casing")) or casing
    except (OSError, ValueError):
        pass
    return required, casing


def load_rules(path):
    """Return (required or None, casing or None, {param: set of lower-case allowed values})."""
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("the rules file is not a JSON object")
    allowed_src = data.get("allowed") if isinstance(data.get("allowed"), dict) else data
    allowed = {}
    for key, val in allowed_src.items():
        if not str(key).lower().startswith("utm_"):
            continue
        vals = entry_value(val)
        if not isinstance(vals, list):
            raise ValueError(f"{key}: the allowed values are not a list")
        allowed[str(key).lower()] = {str(v).strip().lower() for v in vals}
    req = entry_value(data.get("required"))
    casing = entry_value(data.get("casing"))
    return (list(req) if isinstance(req, list) else None), casing, allowed


def clean_url(raw):
    url = html.unescape(raw.strip())
    while url and url[-1] in ".,;:!?*_":
        url = url[:-1]
    return url


def links_from_csv(path, column):
    """Yield (where, url) for each URL in the link column(s); raise LookupError if none is found."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    if not rows:
        return [], []
    head = rows[0]
    if column:
        cols = [i for i, h in enumerate(head) if h.strip() == column or norm_header(h) == norm_header(column)]
        if not cols:
            raise LookupError(f"no column named {column!r}; columns seen: {', '.join(head)}")
    else:
        cols = [i for i, h in enumerate(head) if norm_header(h) in LINK_COLUMNS]
        if not cols:
            for i in range(len(head)):
                vals = [r[i].strip() for r in rows[1:] if i < len(r) and r[i].strip()]
                if vals and sum(v.lower().startswith(("http://", "https://")) for v in vals) * 2 > len(vals):
                    cols.append(i)
        if not cols:
            raise LookupError(f"no link column found; columns seen: {', '.join(head)}. Name one with --column")
    out, unreadable = [], []
    for n, row in enumerate(rows[1:], start=2):
        for i in cols:
            cell = row[i].strip() if i < len(row) else ""
            if not cell:
                continue
            where = f"{path.name}:line {n}" + (f" ({head[i]})" if len(cols) > 1 else "")
            if cell.lower().startswith(("http://", "https://")):
                out.append((where, clean_url(cell)))
            else:
                unreadable.append(f"{where}: {cell[:60]!r} is not an http(s) link")
    return out, unreadable


def links_from_doc(path):
    text = path.read_text(encoding="utf-8")
    out = []
    for n, line in enumerate(text.splitlines(), start=1):
        for m in URL_RE.finditer(line):
            out.append((f"{path.name}:line {n}", clean_url(m.group(0))))
    return out


def casing_ok(value, casing):
    if casing == "lower":
        return value == value.lower()
    if casing == "upper":
        return value == value.upper()
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", type=pathlib.Path, help="a .csv, a document (.md .txt .html), or a folder of them")
    ap.add_argument("--rules", help="your rules JSON: allowed values, and optionally required parameters and casing")
    ap.add_argument("--column", help="the CSV column that holds the links")
    ap.add_argument("--casing", choices=["lower", "upper", "any"], help="casing for utm_ values (default from the rules, else lower)")
    ap.add_argument("--skip-allowed", action="store_true", help="do not compare values with an allowed list (said in the output)")
    ap.add_argument("--all-links", action="store_true", help="in documents, fail untagged links too")
    args = ap.parse_args()

    if not args.path.exists():
        print(f"{args.path} does not exist")
        print(f"blocked: {args.path} not found; give the CSV, document or folder of campaign links")
        return 2
    required, casing = load_defaults()
    allowed = None
    if args.rules:
        try:
            r_req, r_casing, allowed = load_rules(args.rules)
        except (OSError, ValueError) as exc:
            print(f"cannot read the rules file {args.rules}: {exc}")
            print("blocked: the rules file is missing or not valid JSON in the format of references/utm-rules.example.json")
            return 2
        required = r_req or required
        casing = r_casing or casing
    if args.casing:
        casing = args.casing
    if casing not in ("lower", "upper", "any"):
        print(f"blocked: casing {casing!r} in the rules file is not lower, upper or any")
        return 2
    required = [str(p).lower() for p in required]

    files = [args.path] if args.path.is_file() else sorted(
        p for p in args.path.rglob("*")
        if p.is_file() and not any(part.startswith(".") for part in p.relative_to(args.path).parts)
        and p.suffix.lower() in DOC_EXT | {".csv"})
    links, unverified, info, warns, fails = [], [], [], [], []
    for f in files:
        try:
            if f.suffix.lower() == ".csv":
                got, bad = links_from_csv(f, args.column)
                links += [(w, u, True) for w, u in got]
                unverified += bad
            elif f.suffix.lower() in DOC_EXT:
                links += [(w, u, args.all_links) for w, u in links_from_doc(f)]
            else:
                print(f"blocked: {f.name} is not a .csv, .md, .txt or .html file; export it to one of those first")
                return 2
        except LookupError as exc:
            print(f"{f.name}: {exc}")
            print(f"blocked: no link column in {f.name}; run again with --column <name>")
            return 2
        except (UnicodeDecodeError, csv.Error) as exc:
            unverified.append(f"{f.name}: could not be read as UTF-8 text ({exc.__class__.__name__})")

    print(f"checked: {len(links)} link(s) in {len(files)} file(s); required {', '.join(required)}; casing {casing}")
    if not links:
        for u in unverified:
            print(f"NOT VERIFIED {u}")
        print(f"blocked: no links found in {args.path}")
        return 2

    seen_values = {p: defaultdict(set) for p in SPELL_PARAMS}
    tagged = clean = 0
    for where, url, campaign in links:
        try:
            parts = urlsplit(url)
            if not parts.netloc:
                raise ValueError("no host")
            pairs = parse_qsl(parts.query, keep_blank_values=True)
            frag_pairs = parse_qsl(parts.fragment.split("?", 1)[-1], keep_blank_values=True) if "utm_" in parts.fragment.lower() else []
        except ValueError as exc:
            unverified.append(f"{where}: {url[:80]} could not be parsed ({exc})")
            continue
        utm = [(k.lower(), v) for k, v in pairs if k.lower().startswith("utm_")]
        if frag_pairs:
            warns.append(f"{where}: utm_ parameters after the # in {url[:80]}; many analytics tools read only the query string")
        if not utm and not frag_pairs:
            if campaign:
                fails.append(f"{where}: no UTM parameters at all, missing {', '.join(required)} -- {url[:80]}")
            else:
                info.append(f"{where}: untagged link, not checked -- {url[:80]}")
            continue
        tagged += 1
        bad = []
        counts = defaultdict(int)
        for k, _ in pairs:
            counts[k.lower()] += 1
        for k, c in counts.items():
            if c > 1 and k.startswith("utm_"):
                vals = [v for kk, v in pairs if kk.lower() == k]
                bad.append(f"{k} given {c} times ({', '.join(repr(v) for v in vals)})")
            elif c > 1:
                warns.append(f"{where}: parameter {k} appears {c} times")
        values = {}
        for k, v in utm + [(k.lower(), v) for k, v in frag_pairs if k.lower().startswith("utm_")]:
            values.setdefault(k, v)
        for p in required:
            if not values.get(p, "").strip():
                bad.append(f"missing {p}" if p not in values else f"{p} is empty")
        for k, v in values.items():
            if v.strip() and not casing_ok(v, casing):
                bad.append(f"{k} {v!r} is not {casing} case")
            if v != v.strip() or "  " in v:
                warns.append(f"{where}: {k} {v!r} has leading, trailing or double spaces")
            if allowed is not None and k in allowed and v.strip() and v.strip().lower() not in allowed[k]:
                bad.append(f"{k} {v!r} is not in the allowed list")
            if k in seen_values and v.strip():
                seen_values[k][spelling_key(v)].add(v)
        if bad:
            fails.append(f"{where}: {'; '.join(bad)} -- {url[:80]}")
        else:
            clean += 1

    for p in SPELL_PARAMS:
        for key, spellings in sorted(seen_values[p].items()):
            if len(spellings) > 1:
                fails.append(f"{p} spelled {len(spellings)} ways: {', '.join(repr(s) for s in sorted(spellings))}")

    if tagged == 0 and not fails and not unverified:
        for x in warns + info:
            print(("WARN " if x in warns else "INFO ") + x)
        print(f"RESULT pass: nothing to check, no tagged campaign links among {len(links)} link(s)")
        return 0
    if allowed is None and not args.skip_allowed:
        unverified.append("allowed values: no --rules file given, so utm_source and utm_medium were not compared "
                          "with an allowed list (use --rules, or --skip-allowed to choose not to)")
    elif allowed is None:
        info.append("allowed values not checked: --skip-allowed was given")
    else:
        listed = ", ".join(sorted(allowed)) or "nothing"
        info.append(f"allowed values from {args.rules} for: {listed}")

    print(f"tagged links fine: {clean} of {tagged}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked")
        return 2
    print(f"RESULT pass: {tagged} tagged link(s), parameters present, cased and spelled one way")
    return 0


if __name__ == "__main__":
    sys.exit(main())
