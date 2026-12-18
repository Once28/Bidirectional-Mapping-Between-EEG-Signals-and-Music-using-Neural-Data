#!/usr/bin/env python3
"""Check the money figures in an investor update against a monthly metrics sheet, and against each other. Read-only.

  update_check.py update.md metrics.csv                       month taken from the update's heading
  update_check.py update.md metrics.csv --month 2026-11       say which month the update reports
  update_check.py update.md metrics.csv --map mrr="Monthly Recurring" --map cash=closing_cash

Inputs:
  update   a .md or .txt file: the investor update as it will be sent
  metrics  a CSV with one row per month: a month column (2026-11, 2026-11-30 or "Nov 2026") and columns such as
           mrr, arr, revenue, cash, burn, customers, new_customers, churned, headcount, gross_margin.
           Column names are matched by the aliases in references/metrics.json; --map METRIC=COLUMN overrides.

What it does:
  - finds the month the update reports (--month, else the first "November 2026" or "2026-11" near the top)
  - finds each metric mention (MRR, ARR, revenue, cash, burn, runway, customers, churn, headcount, gross
    margin, growth %) with the figure written next to it: $1.2M, 1,200,000, 85k, 12%, 18 months, Rs 4.2 cr
  - compares each figure with the sheet for that month at the precision it is written in: "$1.2M" passes
    for a sheet value from 1,150,000 to 1,250,000; "about", "over" and "under" are read as written
  - works out figures the sheet has no column for: ARR = MRR x 12, runway = cash / burn, churn rate =
    churned / customers of the month before, growth % = this month against last month (or last year for YoY)
  - checks the update against itself: ARR and MRR written together must agree, runway written next to cash
    and burn must agree, and the same metric written twice must have the same figure
  - lists words such as "record" or "best ever" as not checked: they are claims, not figures

End states (the last line printed):
  RESULT pass               every metric figure found matches the sheet and the update agrees with itself
  RESULT fail: ...          a figure does not match the sheet, or the update contradicts itself
  RESULT not verified: ...  a metric the sheet cannot give (no column, no month before), or no figures found
  blocked: ...              no update or metrics file, no month column, the month is not in the sheet,
                            no month found in the update (give --month), a bad --map
Exit codes: 0 pass, 1 fail, 2 not verified or blocked.

This checks arithmetic against the user's own sheet. It is not financial advice; a qualified person signs off.
"""
import argparse
import csv
import datetime
import decimal
import json
import pathlib
import re
import sys

D = decimal.Decimal
REFS = pathlib.Path(__file__).resolve().parent.parent / "references" / "metrics.json"

MONTHS = {m.lower(): i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
     "November", "December"], 1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9
MONTH_WORD = r"(January|February|March|April|May|June|July|August|September|October|November|December|" \
             r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\.?"
MONTH_RX = re.compile(MONTH_WORD + r",?\s+(20\d\d)", re.I)
ISO_MONTH_RX = re.compile(r"\b(20\d\d)-(0[1-9]|1[0-2])\b")

SCALES = {"k": D(1000), "thousand": D(1000), "m": D(10) ** 6, "mn": D(10) ** 6, "mm": D(10) ** 6,
          "million": D(10) ** 6, "b": D(10) ** 9, "bn": D(10) ** 9, "billion": D(10) ** 9,
          "l": D(10) ** 5, "lakh": D(10) ** 5, "lakhs": D(10) ** 5, "lac": D(10) ** 5, "lacs": D(10) ** 5,
          "cr": D(10) ** 7, "crore": D(10) ** 7, "crores": D(10) ** 7}
NUMBER_RX = re.compile(
    r"(?P<cur>[$€£₹]|\bRs\.?\s?|\bINR\s?|\bUSD\s?|\bEUR\s?|\bGBP\s?)?"
    r"(?P<num>(?<![\w.])\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|(?<![\w.])\d+(?:\.\d+)?)"
    r"(?P<plus>\+)?"
    r"(?:\s?(?P<scale>k|K|mn|MM|M|m|million|thousand|bn|B|billion|L|lakhs?|lacs?|Cr|cr|crores?)\b)?"
    r"(?P<tail>\s?(?:%|percent\b|per cent\b|pct\b)|\s?(?:months?|mos?\.?)\b|\s?(?:years?|yrs?)\b)?",
)


def blocked(text):
    print(f"blocked: {text}")
    return 2


def fmt(value, places=2):
    if places == 2 and value == value.to_integral_value():
        places = 0
    q = D(1).scaleb(-places)
    return f"{value.quantize(q, rounding=decimal.ROUND_HALF_UP):,}"


def load_refs():
    return json.loads(REFS.read_text(encoding="utf-8"))


def word_rx(phrase):
    if phrase.startswith("\\b") or not phrase[:1].isalnum():
        return phrase
    return r"(?<![\w])" + phrase + r"(?![\w])"


def parse_cell(text):
    raw = (text or "").strip()
    if not raw:
        return None
    neg = raw.startswith("(") and raw.endswith(")")
    raw = re.sub(r"[^\d.\-]", "", raw.replace(",", ""))
    if raw in ("", "-", "."):
        raise ValueError("not a number")
    try:
        value = D(raw)
    except decimal.InvalidOperation as exc:
        raise ValueError("not a number") from exc
    return -value if neg else value


def month_of(text):
    raw = (text or "").strip()
    m = re.match(r"^(20\d\d)[-/](\d{1,2})(?:[-/]\d{1,2})?(?:[T ].*)?$", raw)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    m = re.match(r"^" + MONTH_WORD + r"[\s,-]+(20\d\d|\d\d)$", raw, re.I)
    if m:
        year = m.group(2) if len(m.group(2)) == 4 else "20" + m.group(2)
        return f"{year}-{MONTHS[m.group(1).lower().rstrip('.')]:02d}"
    for f in ("%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y"):
        try:
            d = datetime.datetime.strptime(raw, f)
            return f"{d.year:04d}-{d.month:02d}"
        except ValueError:
            pass
    return None


def shift(month, by):
    y, m = int(month[:4]), int(month[5:])
    m += by
    while m < 1:
        y, m = y - 1, m + 12
    while m > 12:
        y, m = y + 1, m - 12
    return f"{y:04d}-{m:02d}"


def load_sheet(path, metrics, maps):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        raise SystemExit(blocked(f"{path} has no rows"))
    headers = list(rows[0].keys())
    lowered = {h.strip().lower(): h for h in headers if h}
    month_col = next((lowered[n] for n in ("month", "period", "date", "month_end", "month end") if n in lowered), None)
    if not month_col:
        raise SystemExit(blocked(f"no month column in {path} (looked for month, period, date); columns are: "
                                 f"{', '.join(headers)}"))
    columns = {}
    for key, spec in metrics.items():
        if key in maps:
            want = maps[key].strip().lower()
            if want not in lowered:
                raise SystemExit(blocked(f"--map {key}={maps[key]}: no such column; columns are: {', '.join(headers)}"))
            columns[key] = lowered[want]
            continue
        for alias in spec["columns"]:
            if alias.lower() in lowered:
                columns[key] = lowered[alias.lower()]
                break
    sheet, unreadable = {}, []
    for line, row in enumerate(rows, 2):
        month = month_of(row.get(month_col))
        if not month:
            unreadable.append(f"row {line}: month '{row.get(month_col)}' not read")
            continue
        values = {}
        for key, col in columns.items():
            try:
                v = parse_cell(row.get(col))
            except ValueError:
                unreadable.append(f"row {line}: {col} '{row.get(col)}' is not a number")
                continue
            if v is not None:
                values[key] = v
        sheet[month] = values
    return sheet, columns, month_col, unreadable


def update_month(text, given):
    if given:
        m = month_of(given)
        if not m:
            raise SystemExit(blocked(f"--month '{given}' is not a month (use YYYY-MM)"))
        return m, "--month"
    head = "\n".join(text.splitlines()[:8])
    for chunk, where in ((head, "the top of the update"), (text, "the update")):
        found = []
        for m in MONTH_RX.finditer(chunk):
            found.append((m.start(), f"{m.group(2)}-{MONTHS[m.group(1).lower().rstrip('.')]:02d}", m.group(0)))
        for m in ISO_MONTH_RX.finditer(chunk):
            found.append((m.start(), f"{m.group(1)}-{m.group(2)}", m.group(0)))
        if found:
            found.sort()
            return found[0][1], f"'{found[0][2]}' at {where}"
    raise SystemExit(blocked("no month found in the update; give --month YYYY-MM"))


class Figure:
    def __init__(self, m, line, sentence_start):
        self.start, self.end = m.start() + sentence_start, m.end() + sentence_start
        self.text = m.group(0).strip()
        self.line = line
        self.cur = (m.group("cur") or "").strip()
        num = m.group("num")
        self.plus = bool(m.group("plus"))
        self.scale_word = (m.group("scale") or "")
        tail = (m.group("tail") or "").strip().lower()
        self.kind = "plain"
        if tail.startswith(("%", "percent", "per cent", "pct")):
            self.kind = "percent"
        elif tail.startswith("mo"):
            self.kind = "months"
        elif tail.startswith(("year", "yr")):
            self.kind = "years"
        digits = num.replace(",", "")
        places = len(digits.split(".")[1]) if "." in digits else 0
        scale = SCALES.get(self.scale_word.lower(), D(1)) if self.scale_word else D(1)
        if self.scale_word in ("m",) and not self.cur:
            scale = D(10) ** 6
        self.value = D(digits) * scale
        self.step = D(1).scaleb(-places) * scale
        self.scale = scale
        self.places = places
        if self.kind == "years":
            self.value, self.step, self.kind = self.value * 12, self.step * 12, "months"
        self.is_year = (self.kind == "plain" and not self.cur and not self.scale_word and places == 0
                        and 1990 <= self.value <= 2100)

    def fits(self, kind):
        if self.is_year:
            return False
        if kind == "amount":
            return self.kind == "plain"
        if kind == "count":
            return self.kind == "plain" and not self.cur and self.places == 0
        return self.kind == kind


def sentences(text):
    """(line number, start offset, sentence text) for each sentence; markdown table cells count as sentences."""
    out, offset = [], 0
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        if line.lstrip().startswith("|"):
            # a markdown table row is one sentence: its cells are read side by side; separator rows are skipped
            if re.fullmatch(r"[\s|:\-]*", line):
                offset += len(line)
                continue
            line = line.replace("|", " ")
        parts = re.split(r"(?<=[.;!?])\s+(?=[A-Z$€£₹(])|\s[-–—]\s", line.rstrip("\n"))
        pos = 0
        for part in parts:
            if part is None:
                continue
            idx = line.find(part, pos)
            if idx < 0:
                idx = pos
            if part.strip():
                out.append((number, offset + idx, part))
            pos = idx + len(part)
        offset += len(line)
    return out


def find_mentions(text, refs, month):
    metrics = refs["metrics"]
    growth = refs["growth"]
    approx = [w.lower() for w in refs["approximate"]["words"]]
    at_least = [w.lower() for w in refs["at_least_words"]]
    at_most = [w.lower() for w in refs["at_most_words"]]
    rx = {k: [re.compile(word_rx(kw), re.I) for kw in spec["keywords"]] for k, spec in metrics.items()}
    grow_rx = re.compile(r"(?<![\w])(" + "|".join(re.escape(w) for w in growth["keywords"]) + r")(?![\w])", re.I)
    mentions, growths, loose = [], [], []
    for line, start, sentence in sentences(text):
        if re.match(r"^\s*#", sentence) and not re.search(r"\d+\s*%|[$€£₹]", sentence):
            continue
        spans, hits = [], []
        for key, patterns in rx.items():
            for pattern in patterns:
                for m in pattern.finditer(sentence):
                    a, b = m.start(), m.end()
                    if any(a < y and x < b for x, y in spans):
                        continue
                    spans.append((a, b))
                    hits.append((a, b, key))
        figures = [Figure(m, line, start) for m in NUMBER_RX.finditer(sentence)]
        month_spans = [(m.start() + start, m.end() + start) for m in MONTH_RX.finditer(sentence)]
        month_spans += [(m.start() + start, m.end() + start) for m in ISO_MONTH_RX.finditer(sentence)]
        figures = [f for f in figures if not any(a <= f.start < b for a, b in month_spans)]
        pairs = []
        for a, b, key in hits:
            kind = metrics[key]["kind"]
            for i, f in enumerate(figures):
                if not f.fits(kind):
                    continue
                fa, fb = f.start - start, f.end - start
                if a <= fa and fb <= b:
                    cost = 0  # the figure sits inside the phrase, as in "lost 6 customers"
                elif fa >= b:
                    gap = fa - b
                    if gap > 70:
                        continue
                    cost = gap
                    lo, hi = b, fa
                elif fb <= a:
                    gap = a - fb
                    if gap > 40:
                        continue
                    cost = gap if gap <= 2 else gap + 15  # "17 new customers", "$1.2M ARR": the figure leads
                    lo, hi = fb, a
                else:
                    continue
                if cost and any(lo <= x and y <= hi for x, y, _ in hits):
                    continue  # another metric is named between the two: the figure belongs to that one
                pairs.append((cost, a, key, i))
        pairs.sort()
        used_hit, used_fig = set(), set()
        for cost, a, key, i in pairs:
            if a in used_hit or i in used_fig:
                continue
            used_hit.add(a)
            used_fig.add(i)
            f = figures[i]
            before = sentence[max(0, f.start - start - 22):f.start - start].lower()
            mode = "exact"
            if f.plus or any(re.search(r"(?<![\w])" + re.escape(w) + r"\s*$", before) for w in at_least):
                mode = "at_least"
            elif any(re.search(r"(?<![\w])" + re.escape(w) + r"\s*$", before) for w in at_most):
                mode = "at_most"
            elif any(re.search(r"(?<![\w])" + re.escape(w) + r"\s*$", before) or before.rstrip().endswith(w)
                     for w in approx if not w.isalpha()) or \
                    any(re.search(r"(?<![\w])" + re.escape(w) + r"\s*$", before) for w in approx if w.isalpha()):
                mode = "approx"
            mentions.append({"key": key, "fig": f, "mode": mode, "sentence": sentence.strip()})
        # growth claims: a percent next to a growth word, tied to the nearest metric named in the sentence
        for gm in grow_rx.finditer(sentence):
            pct = [(abs((f.start - start) - gm.end()), j, f) for j, f in enumerate(figures)
                   if f.kind == "percent" and j not in used_fig and 0 <= (f.start - start) - gm.end() <= 40]
            if not pct:
                continue
            _, j, f = min(pct)
            used_fig.add(j)
            bases = [(abs(a - gm.start()), key) for a, b, key in hits
                     if metrics[key]["kind"] in ("amount", "count") and key not in ("churned", "new_customers")]
            base = min(bases)[1] if bases else None
            tail = sentence[gm.start():].lower()
            period = "yoy" if any(w in tail for w in growth["yoy_words"]) else "mom"
            falling = gm.group(1).lower() in growth["falling_words"]
            growths.append({"base": base, "fig": f, "period": period, "falling": falling,
                            "sentence": sentence.strip()})
        for j, f in enumerate(figures):
            if j not in used_fig and not f.is_year:
                loose.append(f)
    return mentions, growths, loose


def within(written, actual, step, mode, approx_pct):
    half = step / 2
    if mode == "at_least":
        return actual >= written - half
    if mode == "at_most":
        return actual <= written + half
    tol = half
    if mode == "approx":
        tol = max(half, abs(written) * approx_pct / 100)
    return abs(actual - written) <= tol + D("1e-9")


def as_written(actual, fig):
    """The sheet value written the way the update wrote its figure, for the failure line."""
    if fig.kind == "percent":
        return f"{fmt(actual, max(fig.places, 1))}%"
    if fig.kind == "months":
        return f"{fmt(actual, 1)} months"
    if fig.scale != 1:
        return f"{fig.cur}{fmt(actual / fig.scale, max(fig.places, 1))}{fig.scale_word}"
    return f"{fig.cur}{fmt(actual, fig.places)}"


def sheet_value(key, month, sheet):
    """(value, how) from the sheet, a derived value, or (None, why not)."""
    row = sheet.get(month, {})
    if key in row:
        return (abs(row[key]) if key == "burn" else row[key]), "sheet"
    if key == "arr" and "mrr" in row:
        return row["mrr"] * 12, "MRR x 12 from the sheet"
    if key == "runway" and "cash" in row and "burn" in row:
        burn = abs(row["burn"])
        if burn == 0:
            return None, "burn is 0 in the sheet, so runway has no end"
        return row["cash"] / burn, "cash / burn from the sheet"
    if key == "churn_rate" and "churned" in row:
        prev = sheet.get(shift(month, -1), {})
        if "customers" in prev and prev["customers"] > 0:
            return row["churned"] / prev["customers"] * 100, "churned / customers of the month before"
        return None, "no customer count for the month before"
    return None, "no column for it in the sheet"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("update", help="the investor update, .md or .txt")
    parser.add_argument("metrics", help="the monthly metrics sheet, .csv")
    parser.add_argument("--month", help="the month the update reports, YYYY-MM (default: read from the update)")
    parser.add_argument("--map", action="append", default=[], metavar="METRIC=COLUMN",
                        help="use this sheet column for a metric (repeatable); metrics: " +
                             "mrr, arr, revenue, cash, burn, runway, customers, new_customers, churned, "
                             "churn_rate, headcount, gross_margin")
    args = parser.parse_args()

    refs = load_refs()
    metrics = refs["metrics"]
    approx_pct = D(str(refs["approximate"]["tolerance"]["value"]))
    up, mp = pathlib.Path(args.update), pathlib.Path(args.metrics)
    if not up.is_file():
        return blocked(f"no update file at {up}")
    if not mp.is_file():
        return blocked(f"no metrics sheet at {mp}; the figures need a source to be checked against")
    if mp.suffix.lower() in (".xlsx", ".xls", ".numbers"):
        return blocked(f"{mp.name} is a workbook; export the metrics sheet to CSV (or run sheet-audit on it first)")
    maps = {}
    for item in args.map:
        if "=" not in item:
            return blocked(f"--map '{item}' needs METRIC=COLUMN")
        k, v = item.split("=", 1)
        if k.strip() not in metrics:
            return blocked(f"--map: unknown metric '{k.strip()}'; metrics are: {', '.join(metrics)}")
        maps[k.strip()] = v
    try:
        text = up.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return blocked(f"cannot read {up}: {exc}")
    try:
        sheet, columns, month_col, unreadable = load_sheet(mp, metrics, maps)
        month, month_from = update_month(text, args.month)
    except SystemExit as stop:
        return stop.code
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        return blocked(f"cannot read {mp}: {exc}")
    if month not in sheet:
        have = sorted(sheet)
        return blocked(f"month {month} ({month_from}) is not in the sheet; sheet months: "
                       f"{', '.join(have[:3])}{' ... ' if len(have) > 4 else ', ' if len(have) > 3 else ''}"
                       f"{', '.join(have[-1:]) if len(have) > 3 else ''}")

    print(f"update: {up}")
    print(f"sheet: {mp} (month column '{month_col}'; metric columns: "
          + (", ".join(f"{k}={v}" for k, v in columns.items()) or "none") + ")")
    print(f"month checked: {month} (from {month_from})")
    for item in unreadable:
        print(f"  note: {item}")

    mentions, growths, loose = find_mentions(text, refs, month)
    fails, unverified, passes = [], [], []
    print("\nfigures against the sheet:")
    for m in mentions:
        key, f = m["key"], m["fig"]
        label = metrics[key]["label"]
        where = f"line {f.line}"
        actual, how = sheet_value(key, month, sheet)
        written = {"exact": "", "approx": " (written as approximate)", "at_least": " (written as at least)",
                   "at_most": " (written as at most)"}[m["mode"]]
        if actual is None:
            unverified.append(f"{label} '{f.text}' ({where}): {how}")
            print(f"  NOT VERIFIED {label}: '{f.text}' ({where}): {how}")
            continue
        if within(f.value, actual, f.step, m["mode"], approx_pct):
            passes.append(label)
            print(f"  PASS {label}: '{f.text}' ({where}) matches {fmt(actual)} ({how}){written}")
        else:
            fails.append(f"{label} '{f.text}' ({where}) but {how} gives {fmt(actual)} (~{as_written(actual, f)})")
            print(f"  FAIL {label}: '{f.text}' ({where}){written}, but {how} gives {fmt(actual)}, "
                  f"which would be written {as_written(actual, f)}")

    if growths:
        print("\ngrowth figures:")
    for g in growths:
        f = g["fig"]
        where = f"line {f.line}"
        base = g["base"]
        if not base:
            unverified.append(f"growth '{f.text}' ({where}): no metric named next to it")
            print(f"  NOT VERIFIED growth '{f.text}' ({where}): no metric named next to it, so no base to check")
            continue
        label = metrics[base]["label"]
        before = shift(month, -12 if g["period"] == "yoy" else -1)
        now, how_now = sheet_value(base, month, sheet)
        then, _ = sheet_value(base, before, sheet)
        if now is None or then is None or then == 0:
            why = "no " + label + (f" for {before}" if then is None or then == 0 else f" for {month}")
            unverified.append(f"{label} growth '{f.text}' ({where}): {why}")
            print(f"  NOT VERIFIED {label} growth '{f.text}' ({where}): {why} in the sheet")
            continue
        actual = (now - then) / then * 100
        claimed = -f.value if g["falling"] else f.value
        mode = "exact"
        period = "year on year" if g["period"] == "yoy" else "month on month"
        if within(claimed, actual, f.step, mode, approx_pct):
            passes.append(f"{label} growth")
            print(f"  PASS {label} growth {period}: '{f.text}' ({where}) matches {fmt(actual)}% "
                  f"({fmt(then)} in {before} to {fmt(now)} in {month})")
        else:
            fails.append(f"{label} growth '{f.text}' ({where}) but the sheet gives {fmt(actual)}% {period}")
            print(f"  FAIL {label} growth {period}: '{f.text}' ({where}), but the sheet gives {fmt(actual)}% "
                  f"({fmt(then)} in {before} to {fmt(now)} in {month})")

    # the update against itself
    print("\nthe update against itself:")
    by_key = {}
    for m in mentions:
        by_key.setdefault(m["key"], []).append(m)
    self_checks = 0
    for key, group in by_key.items():
        exact = [m for m in group if m["mode"] == "exact"]
        for a, b in zip(exact, exact[1:]):
            self_checks += 1
            step = max(a["fig"].step, b["fig"].step)
            if not within(a["fig"].value, b["fig"].value, step, "exact", approx_pct):
                fails.append(f"{metrics[key]['label']} written as '{a['fig'].text}' (line {a['fig'].line}) and "
                             f"'{b['fig'].text}' (line {b['fig'].line})")
                print(f"  FAIL {metrics[key]['label']} is written two ways: '{a['fig'].text}' (line {a['fig'].line}) "
                      f"and '{b['fig'].text}' (line {b['fig'].line})")
    first = {k: v[0] for k, v in by_key.items()}
    if "arr" in first and "mrr" in first:
        self_checks += 1
        a, m = first["arr"]["fig"], first["mrr"]["fig"]
        if within(a.value, m.value * 12, a.step + m.step * 12, first["arr"]["mode"], approx_pct):
            print(f"  PASS ARR '{a.text}' agrees with MRR '{m.text}' x 12 = {fmt(m.value * 12)}")
        else:
            fails.append(f"ARR '{a.text}' does not equal MRR '{m.text}' x 12 = {fmt(m.value * 12)}")
            print(f"  FAIL ARR '{a.text}' (line {a.line}) does not equal MRR '{m.text}' x 12 = {fmt(m.value * 12)}")
    if "runway" in first and "cash" in first and "burn" in first and first["burn"]["fig"].value > 0:
        self_checks += 1
        r, c, b = first["runway"]["fig"], first["cash"]["fig"], first["burn"]["fig"]
        implied = c.value / b.value
        if within(r.value, implied, r.step, first["runway"]["mode"], approx_pct):
            print(f"  PASS runway '{r.text}' agrees with cash '{c.text}' / burn '{b.text}' = {fmt(implied, 1)} months")
        else:
            fails.append(f"runway '{r.text}' but cash '{c.text}' / burn '{b.text}' = {fmt(implied, 1)} months")
            print(f"  FAIL runway '{r.text}' (line {r.line}), but cash '{c.text}' / burn '{b.text}' in the same "
                  f"update = {fmt(implied, 1)} months")
    if not self_checks:
        print("  nothing to compare: no metric is written twice as an exact figure, and the update does not give "
              "both ARR and MRR, or runway with both cash and burn")

    words = []
    for w in refs["unchecked_words"]:
        for m in re.finditer(r"(?<![\w])" + re.escape(w) + r"(?![\w])", text, re.I):
            words.append(f"'{m.group(0)}' (line {text.count(chr(10), 0, m.start()) + 1})")
    if words:
        print("\nnot checked (claims, not figures): " + ", ".join(words))
    if loose:
        shown = ", ".join(f"'{f.text}' (line {f.line})" for f in loose[:12])
        more = f" and {len(loose) - 12} more" if len(loose) > 12 else ""
        print(f"\nnumbers not tied to a metric, not checked: {shown}{more}")

    total = len(mentions) + len(growths)
    print(f"\nchecked: {total} figure(s); {len(passes)} match, {len(fails)} wrong, {len(unverified)} not verified")
    print("This is arithmetic against the user's own sheet, not financial advice.")
    if fails:
        print(f"RESULT fail: {len(fails)} figure(s) wrong: " + "; ".join(fails[:3]) + (" ..." if len(fails) > 3 else ""))
        return 1
    if total == 0:
        print("RESULT not verified: no metric figures found in the update (MRR, ARR, revenue, cash, burn, runway, "
              "customers, churn, headcount, growth %)")
        return 2
    if unverified:
        print(f"RESULT not verified: {len(unverified)} figure(s) could not be checked: " + "; ".join(unverified[:3]))
        return 2
    print(f"RESULT pass: {len(passes)} figure(s) in the {month} update match the sheet and agree with each other")
    return 0


if __name__ == "__main__":
    sys.exit(main())
