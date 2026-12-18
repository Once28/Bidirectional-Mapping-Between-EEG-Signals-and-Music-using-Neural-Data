#!/usr/bin/env python3
"""Group feedback rows into counted themes from a keyword theme map, with quote samples, the unthemed rows,
and the change against a previous period. Read-only.

  feedback_themes.py feedback.csv --themes themes.json
  feedback_themes.py reviews.json --themes themes.json --previous last-month.csv
  feedback_themes.py all.csv --themes themes.json --since 2026-11-01 --until 2026-11-30 \\
                     --prev-since 2026-10-01 --prev-until 2026-10-31
  feedback_themes.py survey.jsonl --themes themes.json --text-column answer --out report.json

Input: a CSV, a JSON file (a list of objects, or {"rows": [...]}) or JSON lines (.jsonl), one feedback row each.
Columns are found by common names (text, feedback, comment, review, body, message, response; id, ticket_id,
review_id; source, channel; date, created_at, submitted_at). --text-column, --id-column, --date-column and
--source-column name a column the script missed.

Theme map (JSON): {"themes": {"Billing": {"keywords": ["invoice", "charged twice", "refund*"],
                                          "exclude": ["refund policy page"]}}}
Keywords match whole words, case ignored; a trailing * matches any word ending ("refund*" = refund, refunds,
refunded). A row with an exclude phrase is not counted in that theme. A row can be in more than one theme.
references/theme-map.json is a made-up example; without --themes the script uses it and says so.

What it reports:
  themes      rows per theme, share of themed-or-not rows, and up to --samples quotes (verbatim, with row id)
  unthemed    rows that match no theme, counted and listed by id
  changes     with --previous or --prev-since/--prev-until: each theme's count and share in both periods,
              the change in percentage points, NEW and GONE themes, and RISE when the share went up by at
              least --rise-points and the theme has at least --min-count rows now
What fails (exit 1):
  - unthemed rows above --max-unthemed per cent of rows with text (the map does not cover the feedback)
  - a keyword listed in two themes (the map double counts)
  - one id with two different texts (conflicting rows)
  - a RISE, only when --fail-on-rise is given
Not verified (exit 2): rows with no text (unless --allow-empty), dates that cannot be read when filtering by
date, or a previous period with no usable rows. Blocked (exit 2): no input, no rows, no text column, no
usable theme map, or an output file that already exists.
Default limits come from references/limits.json. The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
REFS = HERE.parent / "references"
EXAMPLE_MAP = REFS / "theme-map.json"
LIMITS = REFS / "limits.json"

ALIASES = {
    "text": ["text", "feedback", "comment", "comments", "review", "review_text", "body", "message", "response",
             "answer", "verbatim", "description", "content", "note"],
    "id": ["id", "row_id", "ticket_id", "review_id", "response_id", "feedback_id", "ticket", "ref"],
    "source": ["source", "channel", "origin", "type"],
    "date": ["date", "created_at", "created", "submitted_at", "submitted", "received", "timestamp"],
}


class Blocked(Exception):
    pass


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def pct(part, whole):
    if not whole:
        return Decimal("0")
    return (Decimal(part) * 100 / Decimal(whole)).quantize(Decimal("0.1"), ROUND_HALF_UP)


def load_limits():
    out = {"max_unthemed_percent": Decimal("20"), "rise_points": Decimal("10"), "min_count": 3, "samples": 3}
    try:
        data = json.loads(LIMITS.read_text(encoding="utf-8"))
        for key in out:
            if isinstance(data.get(key), dict) and "value" in data[key]:
                v = data[key]["value"]
                out[key] = int(v) if key in ("min_count", "samples") else Decimal(str(v))
    except (OSError, ValueError):
        pass
    return out


def read_rows(path):
    if not path.exists():
        raise Blocked(f"{path} does not exist")
    if path.is_dir():
        raise Blocked(f"{path} is a folder; give one CSV, JSON or JSON-lines file")
    suffix = path.suffix.lower()
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise Blocked(f"cannot read {path.name}: {exc}")
    if suffix == ".jsonl":
        rows = []
        for n, line in enumerate(raw.splitlines(), 1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    raise Blocked(f"{path.name} line {n} is not JSON")
    elif suffix == ".json":
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise Blocked(f"{path.name} is not valid JSON: {exc}")
        rows = data.get("rows") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise Blocked(f"{path.name}: expected a list of rows or {{\"rows\": [...]}}")
    else:
        rows = list(csv.DictReader(raw.splitlines()))
    rows = [r for r in rows if isinstance(r, dict)]
    if not rows:
        raise Blocked(f"no feedback rows in {path.name}")
    return rows


def find_columns(rows, given):
    headers = []
    for r in rows:
        for h in r:
            if h not in headers:
                headers.append(h)
    normed = {norm(h): h for h in headers}
    cols = {}
    for canon, names in ALIASES.items():
        want = given.get(canon)
        if want:
            if want in headers:
                cols[canon] = want
            elif norm(want) in normed:
                cols[canon] = normed[norm(want)]
            else:
                raise Blocked(f"--{canon}-column '{want}' not found; columns seen: {', '.join(map(str, headers))}")
            continue
        for n in names:
            if n in normed and normed[n] not in cols.values():
                cols[canon] = normed[n]
                break
    if "text" not in cols:
        raise Blocked(f"no feedback text column; columns seen: {', '.join(map(str, headers))}. "
                      f"Name it with --text-column")
    return cols


def parse_date(text):
    s = str(text or "").strip()[:10]
    return datetime.date.fromisoformat(s)


def build_rows(rows, cols, label):
    out = []
    for i, r in enumerate(rows, 1):
        get = lambda c: str(r.get(cols[c]) if r.get(cols[c]) is not None else "").strip() if c in cols else ""
        out.append({"id": get("id") or f"{label} row {i}", "text": get("text"), "source": get("source"),
                    "date": get("date")})
    return out


def filter_dates(rows, since, until, has_date, problems, label):
    if not since and not until:
        return rows
    if not has_date:
        raise Blocked(f"--since/--until need a date column in the {label} rows; name it with --date-column")
    kept, bad = [], []
    for r in rows:
        try:
            d = parse_date(r["date"])
        except ValueError:
            bad.append(r["id"])
            continue
        if (since and d < since) or (until and d > until):
            continue
        kept.append(r)
    if bad:
        problems.append(f"{label}: {len(bad)} rows with a date that cannot be read, left out: {', '.join(bad[:10])}")
    return kept


def load_themes(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise Blocked(f"theme map {path} does not exist")
    except ValueError as exc:
        raise Blocked(f"theme map {path.name} is not valid JSON: {exc}")
    themes = data.get("themes") if isinstance(data, dict) else None
    if not isinstance(themes, dict) or not themes:
        raise Blocked(f"theme map {path.name} has no \"themes\" object")
    out = {}
    for name, spec in themes.items():
        if isinstance(spec, list):
            spec = {"keywords": spec}
        if not isinstance(spec, dict):
            raise Blocked(f"theme '{name}' in {path.name} is not a list or an object")
        if isinstance(spec.get("value"), dict):
            spec = dict(spec["value"], **{k: v for k, v in spec.items() if k != "value"})
        kws = [str(k).strip() for k in spec.get("keywords", []) if str(k).strip()]
        if not kws:
            raise Blocked(f"theme '{name}' in {path.name} has no keywords")
        out[name] = {"keywords": kws, "exclude": [str(k).strip() for k in spec.get("exclude", []) if str(k).strip()]}
    return out


def pattern(keyword):
    words = keyword.lower().split()
    parts = [re.escape(w[:-1]) + r"\w*" if w.endswith("*") else re.escape(w) for w in words]
    return re.compile(r"(?<!\w)" + r"\s+".join(parts) + (r"" if words[-1].endswith("*") else r"(?!\w)"), re.I)


def compile_themes(themes):
    return {name: ([(k, pattern(k)) for k in spec["keywords"]], [pattern(k) for k in spec["exclude"]])
            for name, spec in themes.items()}


def classify(rows, compiled):
    hits = {name: [] for name in compiled}
    unthemed = []
    for r in rows:
        matched = False
        for name, (kws, excl) in compiled.items():
            if any(p.search(r["text"]) for p in excl):
                continue
            kw = next((k for k, p in kws if p.search(r["text"])), None)
            if kw:
                hits[name].append((r, kw))
                matched = True
        if not matched:
            unthemed.append(r)
    return hits, unthemed


def dedupe(rows, fails, warns, label):
    seen, out = {}, []
    for r in rows:
        if r["id"] in seen:
            if seen[r["id"]] != r["text"]:
                fails.append(f"{label}: id {r['id']} appears twice with different text")
            else:
                warns.append(f"{label}: id {r['id']} appears twice with the same text; counted once")
            continue
        seen[r["id"]] = r["text"]
        out.append(r)
    return out


def quote(text, width=160):
    t = " ".join(text.split())
    return t if len(t) <= width else t[:width - 3] + "..."


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="feedback rows: .csv, .json or .jsonl")
    ap.add_argument("--themes", help="theme map JSON (default: the made-up example in references/)")
    ap.add_argument("--previous", help="feedback rows of the previous period (same formats)")
    ap.add_argument("--since", help="current period start, YYYY-MM-DD (needs a date column)")
    ap.add_argument("--until", help="current period end, YYYY-MM-DD, inclusive")
    ap.add_argument("--prev-since", help="previous period start; without --previous, read from the input file")
    ap.add_argument("--prev-until", help="previous period end, inclusive")
    ap.add_argument("--text-column")
    ap.add_argument("--id-column")
    ap.add_argument("--date-column")
    ap.add_argument("--source-column")
    ap.add_argument("--samples", type=int, help="quotes per theme (default from references/limits.json)")
    ap.add_argument("--max-unthemed", help="per cent of rows that may match no theme before the run fails")
    ap.add_argument("--rise-points", help="share increase in percentage points that counts as a RISE")
    ap.add_argument("--min-count", type=int, help="rows a theme needs now before a RISE is flagged")
    ap.add_argument("--fail-on-rise", action="store_true", help="a RISE fails the run")
    ap.add_argument("--allow-empty", action="store_true", help="rows with no text are skipped, not 'not verified'")
    ap.add_argument("--out", help="write a JSON report to this NEW file (refuses to overwrite)")
    args = ap.parse_args()

    limits = load_limits()
    samples = args.samples if args.samples is not None else limits["samples"]
    min_count = args.min_count if args.min_count is not None else limits["min_count"]
    fails, warns, unverified = [], [], []

    try:
        nums = {}
        for flag, value, default in (("--max-unthemed", args.max_unthemed, limits["max_unthemed_percent"]),
                                     ("--rise-points", args.rise_points, limits["rise_points"])):
            try:
                nums[flag] = Decimal(value) if value else default
            except InvalidOperation:
                raise Blocked(f"{flag} '{value}' is not a number")
            if not nums[flag].is_finite() or nums[flag] < 0:
                raise Blocked(f"{flag} '{value}' must be a number of 0 or more")
        max_unthemed, rise_points = nums["--max-unthemed"], nums["--rise-points"]
        dates = {}
        for k in ("since", "until", "prev_since", "prev_until"):
            v = getattr(args, k)
            try:
                dates[k] = datetime.date.fromisoformat(v) if v else None
            except ValueError:
                raise Blocked(f"--{k.replace('_', '-')} '{v}' is not YYYY-MM-DD")
        out_path = pathlib.Path(args.out) if args.out else None
        if out_path and out_path.exists():
            raise Blocked(f"{out_path} already exists; give a new file name for --out")
        given = {"text": args.text_column, "id": args.id_column, "date": args.date_column,
                 "source": args.source_column}
        src = pathlib.Path(args.input)
        raw = read_rows(src)
        cols = find_columns(raw, given)
        rows = build_rows(raw, cols, src.name)
        rows = filter_dates(rows, dates["since"], dates["until"], "date" in cols, unverified, "current period")

        theme_path = pathlib.Path(args.themes) if args.themes else EXAMPLE_MAP
        themes = load_themes(theme_path)
        if not args.themes:
            warns.append("no --themes given: using the made-up example map in references/theme-map.json; "
                         "replace it with your own themes")

        prev_rows = None
        if args.previous or dates["prev_since"] or dates["prev_until"]:
            psrc = pathlib.Path(args.previous) if args.previous else src
            try:
                praw = read_rows(psrc)
                pcols = find_columns(praw, given)
                prev_rows = build_rows(praw, pcols, psrc.name)
                prev_rows = filter_dates(prev_rows, dates["prev_since"], dates["prev_until"], "date" in pcols,
                                         unverified, "previous period")
            except Blocked as exc:
                unverified.append(f"previous period: {exc}")
                prev_rows = None
    except Blocked as exc:
        print(f"blocked: {exc}")
        return 2

    print(f"Checked {src.name}: {len(rows)} rows; text column '{cols['text']}'"
          + (f", id column '{cols['id']}'" if "id" in cols else ", no id column (row numbers used)")
          + f"; theme map {theme_path.name} with {len(themes)} themes")

    # theme map: keyword in two themes
    owner = {}
    for name, spec in themes.items():
        for k in spec["keywords"]:
            owner.setdefault(k.lower(), []).append(name)
    for k, names in owner.items():
        if len(set(names)) > 1:
            fails.append(f"theme map: keyword '{k}' is in {' and '.join(sorted(set(names)))}; rows are double counted")

    rows = dedupe(rows, fails, warns, "current period")
    empty = [r for r in rows if not r["text"]]
    rows = [r for r in rows if r["text"]]
    if empty:
        msg = f"{len(empty)} rows have no text: {', '.join(r['id'] for r in empty[:10])}"
        if args.allow_empty:
            warns.append(msg + " (skipped, --allow-empty)")
        else:
            unverified.append(msg + " (cannot be themed; --allow-empty skips them)")
    if not rows:
        print("blocked: no rows with feedback text to theme")
        return 2

    compiled = compile_themes(themes)
    hits, unthemed = classify(rows, compiled)
    total = len(rows)
    print(f"\nThemes ({total} rows with text; a row can be in more than one theme):")
    order = sorted(hits, key=lambda n: (-len(hits[n]), n))
    for name in order:
        h = hits[name]
        print(f"  {name}: {len(h)} rows ({pct(len(h), total)}%)")
        for r, kw in h[:max(samples, 0)]:
            print(f"    \"{quote(r['text'])}\" ({r['id']}, matched '{kw}')")
        if not h:
            warns.append(f"theme '{name}' matched no rows")

    share_unthemed = pct(len(unthemed), total)
    print(f"\nUnthemed: {len(unthemed)} of {total} rows ({share_unthemed}%), limit {max_unthemed}%")
    for r in unthemed[:25]:
        print(f"    {r['id']}: \"{quote(r['text'], 100)}\"")
    if len(unthemed) > 25:
        print(f"    ... and {len(unthemed) - 25} more")
    if share_unthemed > max_unthemed:
        fails.append(f"{len(unthemed)} of {total} rows ({share_unthemed}%) match no theme, above the "
                     f"{max_unthemed}% limit; add themes or keywords for them")

    changes = []
    if prev_rows is not None:
        prev_rows = dedupe(prev_rows, fails, warns, "previous period")
        prev_rows = [r for r in prev_rows if r["text"]]
        if not prev_rows:
            unverified.append("previous period has no rows with text; changes not compared")
        else:
            phits, punthemed = classify(prev_rows, compiled)
            ptotal = len(prev_rows)
            print(f"\nChanges against the previous period ({ptotal} rows with text):")
            for name in order:
                now_n, was_n = len(hits[name]), len(phits[name])
                now_s, was_s = pct(now_n, total), pct(was_n, ptotal)
                delta = now_s - was_s
                tag = ""
                if was_n == 0 and now_n > 0:
                    tag = "NEW"
                elif now_n == 0 and was_n > 0:
                    tag = "GONE"
                if delta >= rise_points and now_n >= min_count:
                    tag = (tag + " RISE").strip()
                sign = "+" if delta > 0 else ""
                print(f"  {name}: {was_n} ({was_s}%) -> {now_n} ({now_s}%), {sign}{delta} points {tag}".rstrip())
                changes.append({"theme": name, "previous": was_n, "previous_share": str(was_s), "now": now_n,
                                "now_share": str(now_s), "points": str(delta), "tag": tag})
                if "RISE" in tag:
                    msg = f"{name} rose {sign}{delta} points ({was_s}% -> {now_s}%)"
                    (fails if args.fail_on_rise else warns).append(("RISE " if args.fail_on_rise else "RISE: ") + msg)
            print(f"  unthemed: {len(punthemed)} ({pct(len(punthemed), ptotal)}%) -> {len(unthemed)} "
                  f"({share_unthemed}%)")

    if out_path:
        report = {"input": str(src), "rows": total, "themes": {n: {"count": len(hits[n]),
                  "share": str(pct(len(hits[n]), total)), "ids": [r["id"] for r, _ in hits[n]]} for n in order},
                  "unthemed": [r["id"] for r in unthemed], "changes": changes}
        try:
            with open(out_path, "x", encoding="utf-8") as fh:
                json.dump(report, fh, indent=2)
            print(f"\nWrote {out_path}")
        except FileExistsError:
            print(f"blocked: {out_path} already exists")
            return 2

    print()
    for w in warns:
        print(f"WARN {w}")
    for u in unverified:
        print(f"NOT VERIFIED {u}")
    for f in fails:
        print(f"FAIL {f}")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s): {fails[0]}")
        return 1
    if unverified:
        print(f"RESULT not verified: {unverified[0]}")
        return 2
    print(f"{total} rows in {len(themes)} themes, {len(unthemed)} unthemed")
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
