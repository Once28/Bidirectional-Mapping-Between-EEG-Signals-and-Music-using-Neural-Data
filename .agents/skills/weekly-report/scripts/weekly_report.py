#!/usr/bin/env python3
"""Tie every number in a weekly company report (Markdown) to its source CSV for the stated week. Read-only.

  weekly_report.py report.md --sources metrics/                 a folder of CSVs (money.csv, sales.csv, ...)
  weekly_report.py report.md --sources money.csv sales.csv --week 2026-11-30
  weekly_report.py report.md --sources metrics/ --map "Burn=money.csv:expenses" --out findings.json

What it checks:
  week      the week the report states ("Week of 2026-11-30", "Week: 2026-W49"), or --week; if both are
            given and differ, that is a failure. The previous week is the stated week minus 7 days.
  numbers   each metric line ("- Revenue: $12,400 (+10.7% WoW)") and each Markdown table row
            (| Metric | This week | Last week | WoW |) is matched to a source column by its label, and the
            value must equal that column's value in the row for the stated week, within the precision
            shown ($12.4k accepts 12,350 to 12,450).
  changes   week-over-week changes are recomputed from the source rows for this week and the week before:
            a % is the relative change, pp or a plain number is the difference; a stated last-week value
            must equal the previous row.
  sections  the sections in references/sections.json (Money, Sales, Support, Product) are present as
            headings and not empty; --sections replaces the list.
  prose     numbers in sentences that are not metric lines cannot be tied; they are listed as not verified
            (or as warnings with --prose warn).

Labels match a column by name after lower-casing ("New deals" -> new_deals), then by the aliases in
references/metric-aliases.json, then by --map "Label=file.csv:column" (repeatable). A label found in two
files is not verified until --map picks one. Source CSVs need one row per week, in a column named week,
week_start, week_of, week_beginning, period or date (YYYY-MM-DD or 2026-W49); --week-column names another.

--out writes the findings as JSON to a new file; it refuses to overwrite one. The report and sources are
only read.

Exit codes: 0 = pass, 1 = fail (a number or change that does not match, a missing or empty section, a week
            mismatch), 2 = not verified (a number with no source, no row for the week, a change that cannot
            be computed) or blocked (no report, no sources, no week, a source with no week column).
            The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
REFS = HERE.parent / "references"
WEEK_COLS = ["week", "week_start", "week_of", "week_beginning", "week_starting", "week_commencing", "period", "date"]
VALUE_HEADS = ["this_week", "current", "value", "actual", "this_wk", "now"]
PREV_HEADS = ["last_week", "previous", "prior", "previous_week", "prior_week", "last_wk", "prev"]
CHANGE_HEADS = ["wow", "w_w", "change", "delta", "vs_last_week", "week_over_week", "wow_change", "change_wow"]
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{4}-W\d{1,2}\b")
WEEK_LINE = re.compile(r"week(?:\s+(?:of|starting|beginning|commencing|start))?\s*[:\-]?\s*\**\s*"
                       r"(\d{4}-\d{2}-\d{2}|\d{4}-W\d{1,2})", re.I)
NUM = re.compile(r"(?P<sign>[+\-−])?\s*(?P<cur>[$€£₹]|USD\s|EUR\s|GBP\s|INR\s)?\s*"
                 r"(?P<num>\d[\d,]*(?:\.\d+)?|\.\d+)(?P<suf>\s?(?:bn|mn|[kKmMB]))?"
                 r"(?:(?P<pct>\s*%|\s*pp\b)|(?![A-Za-z]))")
WOW_WORDS = re.compile(r"\bwow\b|w/w|week[\s-]+(?:over|on)[\s-]+week|last week|previous week|prior week|"
                       r"vs\.? last|from last", re.I)
UP = re.compile(r"\b(up|increase[ds]?|rose|grew|higher)\b|↑", re.I)
DOWN = re.compile(r"\b(down|decrease[ds]?|fell|dropped|lower)\b|↓", re.I)
PREV_CTX = re.compile(r"last week|previous week|prior week|\bprev\b|\bwas\b", re.I)
MULT = {"k": Decimal(1000), "m": Decimal(10) ** 6, "mn": Decimal(10) ** 6, "bn": Decimal(10) ** 9, "b": Decimal(10) ** 9}


def norm(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text).strip().lower()).strip("_")


def parse_week(text):
    s = str(text).strip()
    m = re.fullmatch(r"(\d{4})-W(\d{1,2})", s, re.I)
    try:
        if m:
            return datetime.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
        return datetime.date.fromisoformat(s[:10])
    except ValueError:
        return None


def cell_number(text):
    """A source cell as Decimal; None if empty; ValueError if unreadable."""
    s = str(text or "").strip()
    if not s:
        return None
    s = re.sub(r"^[^\d\-\(\.]+", "", s).replace(",", "").replace(" ", "").rstrip("%")
    neg = s.startswith("(") and s.endswith(")")
    try:
        v = Decimal(s.strip("()"))
    except InvalidOperation:
        raise ValueError(text)
    return -v if neg else v


class Token:
    """A number as written in the report, with the precision it was shown at."""

    def __init__(self, m, context=""):
        self.text = m.group(0).strip()
        raw = m.group("num").replace(",", "")
        suf = (m.group("suf") or "").strip().lower()
        mult = MULT.get(suf, Decimal(1))
        self.value = Decimal(raw) * mult
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        self.half = (Decimal(1).scaleb(-decimals) * mult) / 2
        pct = (m.group("pct") or "").strip()
        self.pct, self.pp = pct == "%", pct == "pp"
        sign = m.group("sign")
        self.signed = sign is not None
        if sign in ("-", "−"):
            self.value = -self.value
        if not self.signed and DOWN.search(context):
            self.value, self.signed = -self.value, True
        elif not self.signed and UP.search(context):
            self.signed = True
        self.money = bool(m.group("cur"))


def clean(line):
    line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
    line = re.sub(r"`[^`]*`", " ", line)
    line = line.replace("**", "").replace("__", "")
    return DATE_RE.sub(" ", line)


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_sources(paths, week_col):
    """Return (index normcol -> [(file, col)], data file -> {week: [row]}, problems)."""
    files = []
    for p in paths:
        if p.is_dir():
            files += sorted(p.glob("*.csv"))
        elif p.is_file():
            files.append(p)
        else:
            return None, None, [f"blocked: source {p} does not exist"]
    if not files:
        return None, None, ["blocked: no source CSV files found in " + ", ".join(str(p) for p in paths)]
    index, data, blocked = {}, {}, []
    for f in files:
        with open(f, newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
            heads = list(rows[0].keys()) if rows else []
        normed = {norm(h): h for h in heads if h}
        wc = None
        if week_col:
            wc = week_col if week_col in heads else normed.get(norm(week_col))
        else:
            wc = next((normed[n] for n in WEEK_COLS if n in normed), None)
        if not wc:
            blocked.append(f"blocked: {f.name} has no week column; columns seen: {', '.join(heads) or '(none)'}; "
                           f"name it with --week-column")
            continue
        weeks = {}
        for r in rows:
            w = parse_week(r.get(wc, ""))
            if w:
                weeks.setdefault(w, []).append(r)
        data[f.name] = weeks
        for h in heads:
            if h and h != wc:
                index.setdefault(norm(h), []).append((f.name, h))
    return index, data, blocked


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("report", type=pathlib.Path, help="the weekly report, Markdown")
    ap.add_argument("--sources", type=pathlib.Path, nargs="+", required=True, help="CSV files or folders of CSVs")
    ap.add_argument("--week", help="the week the report covers, YYYY-MM-DD or YYYY-Www")
    ap.add_argument("--week-column", help="the week column in the sources, if not a usual name")
    ap.add_argument("--map", action="append", default=[], help='"Label=file.csv:column" or "Label=column"')
    ap.add_argument("--sections", help="comma-separated required sections; replaces references/sections.json")
    ap.add_argument("--prose", choices=["not-verified", "warn"], default="not-verified",
                    help="how to treat numbers in sentences that cannot be tied (default not-verified)")
    ap.add_argument("--tolerance", default="0", help="extra absolute tolerance on top of the shown precision")
    ap.add_argument("--out", type=pathlib.Path, help="write findings as JSON to this new file")
    a = ap.parse_args()

    if a.out and a.out.exists():
        print(f"blocked: {a.out} exists; --out only writes a new file")
        return 2
    if not a.report.is_file():
        print(f"blocked: report {a.report} does not exist")
        return 2
    try:
        extra_tol = Decimal(a.tolerance)
    except InvalidOperation:
        print(f"blocked: --tolerance {a.tolerance!r} is not a number")
        return 2
    maps = {}
    for m in a.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not Label=file.csv:column")
            return 2
        label, target = m.split("=", 1)
        f, _, col = target.rpartition(":")
        maps[norm(label)] = (f or None, col)

    text = a.report.read_text(encoding="utf-8")
    lines = text.splitlines()
    stated = None
    for ln in lines:
        m = WEEK_LINE.search(ln)
        if m:
            stated = parse_week(m.group(1))
            break
    fails, nv, warns, oks = [], [], [], []
    week = parse_week(a.week) if a.week else stated
    if a.week and week is None:
        print(f"blocked: --week {a.week!r} is not YYYY-MM-DD or YYYY-Www")
        return 2
    if week is None:
        print("blocked: the report states no week (add 'Week of YYYY-MM-DD') and --week was not given")
        return 2
    if a.week and stated and stated != week:
        fails.append(f"FAIL week: the report says week of {stated}, --week says {week}")
    prev = week - datetime.timedelta(days=7)

    index, data, problems = load_sources(a.sources, a.week_column)
    if problems:
        for p in problems:
            print(p)
        return 2
    print(f"checked: {a.report.name}, week {week} (previous {prev})")
    for f, weeks in data.items():
        print(f"source: {f}, {len(weeks)} weeks, columns: {', '.join(sorted({c for k, v in index.items() for (ff, c) in v if ff == f}))}")
    for label, (f, col) in maps.items():
        if f and f not in data:
            print(f"blocked: --map names {f}, which is not among the sources")
            return 2
        if not any(c == col and (f is None or ff == f) for v in index.values() for (ff, c) in v):
            print(f"blocked: --map names column {col!r}, which no source has")
            return 2

    aliases = load_json(REFS / "metric-aliases.json").get("aliases", {})
    alias_of = {}
    for canon, entry in aliases.items():
        for name in entry.get("value", []):
            alias_of.setdefault(norm(name), []).append(norm(canon))

    def find(label):
        key = norm(label)
        if key in maps:
            f, col = maps[key]
            hits = [(ff, c) for v in index.values() for (ff, c) in v if c == col and (f is None or ff == f)]
        else:
            keys = [key] + alias_of.get(key, [])
            hits = []
            for k in keys:
                hits += index.get(k, [])
                if hits:
                    break
        uniq = sorted(set(hits))
        return uniq

    def row(f, w):
        rows = data[f].get(w, [])
        return rows

    def source_value(f, col, w, where):
        rows = row(f, w)
        if not rows:
            return None, f"{f} has no row for the week of {w}"
        if len(rows) > 1:
            return None, f"{f} has {len(rows)} rows for the week of {w}"
        try:
            v = cell_number(rows[0].get(col))
        except ValueError:
            return None, f"{f} {col} for {w} is unreadable: {rows[0].get(col)!r}"
        if v is None:
            return None, f"{f} {col} for {w} is empty"
        return v, None

    def is_fraction(f, col):
        """A column whose every value lies within -1..1 holds fractions (0.021 = 2.1%)."""
        vals = []
        for rows in data[f].values():
            for r in rows:
                try:
                    v = cell_number(r.get(col))
                except ValueError:
                    return False
                if v is not None:
                    vals.append(v)
        return bool(vals) and all(abs(v) <= 1 for v in vals)

    def scaled(tok, v, f, col):
        if tok.pct and is_fraction(f, col):
            return v * 100
        return v

    counts = {"numbers": 0, "tie": 0, "changes": 0, "changes_ok": 0}

    def check_metric(n, label, value_tok, change_toks, prev_toks, extra_toks):
        where = f"L{n} {label}"
        hits = find(label)
        counts["numbers"] += 1
        if not hits:
            nv.append(f"NOT VERIFIED {where}: no source column matches this label; name one with --map \"{label}=file.csv:column\"")
            return
        if len(hits) > 1:
            nv.append(f"NOT VERIFIED {where}: the label matches {', '.join(f'{f}:{c}' for f, c in hits)}; pick one with --map")
            return
        f, col = hits[0]
        cur, why = source_value(f, col, week, where)
        if cur is None:
            nv.append(f"NOT VERIFIED {where}: {why}")
        else:
            s = scaled(value_tok, cur, f, col)
            diff = abs(value_tok.value - s)
            if diff <= value_tok.half + extra_tol:
                counts["tie"] += 1
                oks.append(f"OK   {where}: {value_tok.text} = {f} {col} {cur}")
            else:
                fails.append(f"FAIL {where}: report says {value_tok.text}, {f} {col} for {week} is {cur}")
        for t in extra_toks:
            nv.append(f"NOT VERIFIED {where}: the number {t.text} is not a value or a week-over-week change")
        if not change_toks and not prev_toks:
            return
        p, why = source_value(f, col, prev, where)
        for t in prev_toks:
            counts["changes"] += 1
            if p is None:
                nv.append(f"NOT VERIFIED {where} last week: {why}")
                continue
            ps = scaled(t, p, f, col)
            if abs(t.value - ps) <= t.half + extra_tol:
                counts["changes_ok"] += 1
                oks.append(f"OK   {where} last week: {t.text} = {f} {col} {p}")
            else:
                fails.append(f"FAIL {where} last week: report says {t.text}, {f} {col} for {prev} is {p}")
        for t in change_toks:
            counts["changes"] += 1
            if p is None or cur is None:
                nv.append(f"NOT VERIFIED {where} change: {why or 'no value for this week'}")
                continue
            if t.pct:
                if p == 0:
                    nv.append(f"NOT VERIFIED {where} change: last week was 0, so a % change cannot be computed")
                    continue
                exp = (cur - p) / p * 100
                shown = f"{exp:+.2f}%"
            else:
                exp = scaled(value_tok, cur, f, col) - scaled(value_tok, p, f, col)
                shown = f"{exp:+}" + ("pp" if t.pp else "")
            got = t.value if t.signed else abs(t.value)
            want = exp if t.signed else abs(exp)
            if not t.signed:
                warns.append(f"WARN {where} change: {t.text} gives no direction (+, -, up, down)")
            if abs(got - want) <= t.half + extra_tol:
                counts["changes_ok"] += 1
                oks.append(f"OK   {where} change: {t.text} (source {shown}: {p} -> {cur})")
            else:
                fails.append(f"FAIL {where} change: report says {t.text}, source gives {shown} ({p} -> {cur} in {f} {col})")

    # sections
    headings = []
    for i, ln in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*)$", ln)
        if m:
            headings.append((i, len(m.group(1)), m.group(2).strip()))
    if a.sections:
        required = {s.strip(): [s.strip()] for s in a.sections.split(",") if s.strip()}
    else:
        required = {k: v.get("value", [k]) for k, v in load_json(REFS / "sections.json").get("sections", {}).items()}
    present = 0
    for name, names in required.items():
        found = None
        for i, lvl, title in headings:
            t = norm(title)
            if any(norm(x) and (norm(x) == t or re.search(r"(^|_)" + re.escape(norm(x)) + r"(_|$)", t)) for x in names):
                found = (i, lvl, title)
                break
        if not found:
            fails.append(f"FAIL section missing: {name} (looked for a heading with {', '.join(names)})")
            continue
        i, lvl, title = found
        body = []
        for ln in lines[i + 1:]:
            m = re.match(r"^(#{1,6})\s", ln)
            if m and len(m.group(1)) <= lvl:
                break
            if ln.strip():
                body.append(ln)
        if not body:
            fails.append(f"FAIL section empty: {name} (heading '{title}' has nothing under it)")
        else:
            present += 1

    # metrics
    i = 0
    while i < len(lines):
        raw = lines[i]
        n = i + 1
        if re.match(r"^\s*#", raw) or WEEK_LINE.search(raw) and not NUM.search(clean(raw)):
            i += 1
            continue
        if raw.strip().startswith("|"):
            table = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                table.append((i + 1, [c.strip() for c in lines[i].strip().strip("|").split("|")]))
                i += 1
            head = [norm(c) for c in table[0][1]]
            vi = next((k for k, h in enumerate(head) if h in VALUE_HEADS or parse_week(h.replace("_", "-"))), 1)
            pi = next((k for k, h in enumerate(head) if h in PREV_HEADS), None)
            ci = next((k for k, h in enumerate(head) if h in CHANGE_HEADS), None)
            for ln_no, cells in table[1:]:
                if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
                    continue
                label = clean(cells[0]).strip()
                cell = lambda k: clean(cells[k]) if k is not None and k < len(cells) else ""
                vm = NUM.search(cell(vi))
                if not label or not vm:
                    continue
                ch = [Token(m, cell(ci)) for m in NUM.finditer(cell(ci))]
                pv = [Token(m) for m in NUM.finditer(cell(pi))]
                others = [k for k in range(1, len(cells)) if k not in (vi, pi, ci)]
                ex = [Token(m) for k in others for m in NUM.finditer(cell(k))]
                check_metric(ln_no, label, Token(vm), ch, pv, ex)
            continue
        line = clean(raw)
        m = re.match(r"^\s*(?:[-*+]|\d+[.)])?\s*([A-Za-z][^:]{0,60}?)\s*:\s*(.*)$", line)
        if m and NUM.match(m.group(2).strip()):
            label, rest = m.group(1).strip(), m.group(2).strip()
            toks = list(NUM.finditer(rest))
            value = Token(toks[0])
            after = rest[toks[0].end():]
            ctx_wow = bool(WOW_WORDS.search(after))
            changes, prevs, extras = [], [], []
            for t in toks[1:]:
                window = after[max(0, t.start() - toks[0].end() - 14): t.end() - toks[0].end() + 14]
                tok = Token(t, window)
                if ctx_wow and (tok.signed or tok.pct or tok.pp):
                    changes.append(tok)
                elif ctx_wow and PREV_CTX.search(window):
                    prevs.append(tok)
                else:
                    extras.append(tok)
            check_metric(n, label, value, changes, prevs, extras)
        elif NUM.search(line) and not re.match(r"^\s*(?:[-*+]|\d+[.)])?\s*$", line):
            nums = ", ".join(x.group(0).strip() for x in NUM.finditer(line))
            msg = f"L{n} numbers in prose, not tied to a source: {nums}"
            (nv if a.prose == "not-verified" else warns).append(("NOT VERIFIED " if a.prose == "not-verified" else "WARN ") + msg)
        i += 1

    for line in oks + warns + nv + fails:
        print(line)
    print(f"summary: {counts['numbers']} metric numbers, {counts['tie']} tie to their source; "
          f"{counts['changes']} week-over-week figures, {counts['changes_ok']} recompute; "
          f"sections: {present} of {len(required)} present")
    if a.out:
        a.out.write_text(json.dumps({"report": str(a.report), "week": str(week), "fail": fails, "not_verified": nv,
                                     "warn": warns, "ok": oks}, indent=2), encoding="utf-8")
        print(f"findings written to {a.out}")
    if fails:
        miss = sum(1 for f in fails if "section" in f)
        bits = []
        if len(fails) - miss:
            bits.append(f"{len(fails) - miss} figure(s) do not match their source")
        if miss:
            bits.append(f"{miss} section(s) missing or empty")
        print("RESULT fail: " + "; ".join(bits))
        return 1
    if nv:
        print(f"RESULT not verified: {len(nv)} figure(s) could not be tied to a source")
        return 2
    if counts["numbers"] == 0:
        print("RESULT not verified: the report has no metric lines to tie (use 'Label: value' or a table)")
        return 2
    print(f"RESULT pass: {counts['tie']} numbers and {counts['changes_ok']} changes tie to the sources for {week}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
