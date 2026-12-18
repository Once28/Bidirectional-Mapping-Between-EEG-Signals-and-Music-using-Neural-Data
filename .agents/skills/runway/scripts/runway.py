#!/usr/bin/env python3
"""Months of runway from a bank or ledger export: monthly burn, cash now, and the date cash runs out. Read-only.

  runway.py bank.csv                                  date + signed amount (money in positive) + balance
  runway.py ledger.csv --cash-now 240000              no balance column: give today's cash
  runway.py bank.csv --months 6 --floor 6             average the last 6 full months; fail below 6 months
  runway.py bank.csv --as-of 2026-11-30 --json NEW_FILE

Input: a CSV with a date column and either one signed amount column or a debit/credit pair
(also "money out"/"money in", "withdrawal"/"deposit"). A balance column is optional. Columns are found by
name; --date-col, --amount-col, --debit-col, --credit-col, --balance-col and --tag-col override that.

What it does:
  - parses every row; rows it cannot read are listed by line number
  - leaves out rows whose tag, category, note or description says "one-off" and lists them
  - groups rows by calendar month; the month of --as-of (default: the last date in the file) counts only if
    --as-of is its last day, and the first month counts only if the export starts on its 1st
  - averages net cash flow over the last --months full months (default in references/defaults.json)
  - cash now = --cash-now, else the last balance in the file
  - when a balance column exists, checks every balance = previous balance + the row's amount
  - runway = cash now / average monthly burn; run-out date = as-of date + runway

End states (the last line printed):
  RESULT pass               runway computed from enough full months, every row read, balances add up
                            (a business with no net burn passes with "no run-out date")
  RESULT fail: ...          a balance does not add up, cash is zero or below, or runway is below --floor
  RESULT not verified: ...  too few full months, a month with no rows in the window, or unreadable rows;
                            the figure is still printed and marked unverified
  blocked: ...              no date or amount column, no cash figure, an unreadable file, --json file exists
Exit codes: 0 pass, 1 fail, 2 not verified or blocked.

This is arithmetic on the user's own export. It is not financial advice.
"""
import argparse
import calendar
import csv
import datetime
import decimal
import json
import os
import pathlib
import re
import sys

D = decimal.Decimal
DEFAULTS = pathlib.Path(__file__).resolve().parent.parent / "references" / "defaults.json"

DATE_NAMES = ["date", "transaction date", "txn date", "posted", "posting date", "value date", "booking date", "posted date"]
AMOUNT_NAMES = ["amount", "amt", "net", "value", "transaction amount"]
DEBIT_NAMES = ["debit", "debits", "withdrawal", "withdrawals", "money out", "paid out", "out", "dr"]
CREDIT_NAMES = ["credit", "credits", "deposit", "deposits", "money in", "paid in", "in", "cr"]
BALANCE_NAMES = ["balance", "closing balance", "running balance", "available balance"]
TAG_NAMES = ["tag", "tags", "category", "type", "note", "notes", "memo", "description", "narration", "details"]
DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d-%b-%Y",
                "%b %d %Y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"]


def blocked(text, code=2):
    print(f"blocked: {text}")
    return code


def load_defaults():
    data = json.loads(DEFAULTS.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if isinstance(v, dict) and "value" in v}


def money(value):
    sign = "-" if value < 0 else ""
    return f"{sign}{abs(value):,.2f}"


def parse_amount(text):
    """Return a Decimal, None for an empty cell, or raise ValueError."""
    raw = (text or "").strip()
    if not raw:
        return None
    neg = False
    if raw.startswith("(") and raw.endswith(")"):
        neg, raw = True, raw[1:-1]
    upper = raw.upper()
    if upper.endswith(" DR") or upper.endswith("DR"):
        neg, raw = True, raw[:-2].strip()
    elif upper.endswith(" CR") or upper.endswith("CR"):
        raw = raw[:-2].strip()
    raw = re.sub(r"[^\d.,+\-]", "", raw)
    if raw.count(",") and raw.count("."):
        raw = raw.replace(",", "")
    elif raw.count(",") == 1 and len(raw.split(",")[1]) == 2 and raw.count(".") == 0:
        raw = raw.replace(",", ".")
    else:
        raw = raw.replace(",", "")
    if raw in ("", "+", "-", "."):
        raise ValueError("no number")
    try:
        value = D(raw)
    except decimal.InvalidOperation as exc:
        raise ValueError("not a number") from exc
    return -value if neg else value


def find_column(headers, names, override, label):
    if override:
        for h in headers:
            if h.strip().lower() == override.strip().lower():
                return h
        raise KeyError(f"--{label}-col '{override}' is not a column; columns are: {', '.join(headers)}")
    lowered = {h.strip().lower(): h for h in headers}
    for name in names:
        if name in lowered:
            return lowered[name]
    return None


def pick_date_format(values):
    best, best_n = None, -1
    for fmt in DATE_FORMATS:
        n = 0
        for v in values:
            try:
                datetime.datetime.strptime(v.strip(), fmt)
                n += 1
            except ValueError:
                pass
        if n > best_n:
            best, best_n = fmt, n
    return best


def month_key(d):
    return f"{d.year:04d}-{d.month:02d}"


def months_between(first, last):
    """All month keys from first to last inclusive (date objects of any day)."""
    out, y, m = [], first.year, first.month
    while (y, m) <= (last.year, last.month):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def add_months(d, months_float, days_per_month):
    return d + datetime.timedelta(days=round(float(months_float) * days_per_month))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", help="bank or ledger export (CSV)")
    parser.add_argument("--cash-now", help="cash on hand today; used instead of the last balance in the file")
    parser.add_argument("--months", type=int, help="average burn over the last N full months")
    parser.add_argument("--min-months", type=int, help="fewer full months than this is not verified")
    parser.add_argument("--as-of", help="the date to measure from (YYYY-MM-DD); default: the last date in the file")
    parser.add_argument("--floor", help="fail when runway is below this many months")
    parser.add_argument("--date-col")
    parser.add_argument("--amount-col")
    parser.add_argument("--debit-col")
    parser.add_argument("--credit-col")
    parser.add_argument("--balance-col")
    parser.add_argument("--tag-col")
    parser.add_argument("--json", help="also write the result to this NEW file (refuses to overwrite)")
    args = parser.parse_args()

    try:
        defaults = load_defaults()
    except (OSError, ValueError) as exc:
        return blocked(f"cannot read {DEFAULTS}: {exc}")
    window = args.months or int(defaults["months_window"]["value"])
    min_months = args.min_months or int(defaults["min_months"]["value"])
    days_per_month = float(defaults["days_per_month"]["value"])
    markers = [m.lower() for m in defaults["one_off_markers"]["value"]]
    if window < 1 or min_months < 1:
        return blocked("--months and --min-months must be 1 or more")
    if args.json and os.path.exists(args.json):
        return blocked(f"--json file {args.json} exists; give a new file name")

    path = pathlib.Path(args.file)
    if not path.is_file():
        return blocked(f"{path} is not a file")
    if path.suffix.lower() in (".xlsx", ".xls", ".numbers"):
        return blocked(f"{path.name} is a spreadsheet; export the sheet to CSV first")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return blocked(f"cannot read {path}: {exc}")
    if not text.strip():
        return blocked(f"{path} is empty")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(text.splitlines(), dialect=dialect)
    headers = [h for h in (reader.fieldnames or []) if h is not None]
    if not headers:
        return blocked(f"{path} has no header row")

    try:
        date_col = find_column(headers, DATE_NAMES, args.date_col, "date")
        amount_col = find_column(headers, AMOUNT_NAMES, args.amount_col, "amount")
        debit_col = find_column(headers, DEBIT_NAMES, args.debit_col, "debit")
        credit_col = find_column(headers, CREDIT_NAMES, args.credit_col, "credit")
        balance_col = find_column(headers, BALANCE_NAMES, args.balance_col, "balance")
        tag_cols = [find_column(headers, [], args.tag_col, "tag")] if args.tag_col else \
            [h for h in headers if h.strip().lower() in TAG_NAMES]
    except KeyError as exc:
        return blocked(str(exc).strip("'\""))
    if not date_col:
        return blocked(f"no date column found; columns are: {', '.join(headers)}. Name it with --date-col")
    if args.amount_col or (amount_col and not (debit_col and credit_col)):
        mode = "signed"
    elif debit_col and credit_col:
        mode, amount_col = "debit/credit", None
    else:
        return blocked(f"no amount column and no debit/credit pair found; columns are: {', '.join(headers)}. "
                       "Name them with --amount-col, or --debit-col and --credit-col")

    raw_rows = list(reader)
    fmt = pick_date_format([r.get(date_col) or "" for r in raw_rows if (r.get(date_col) or "").strip()])
    rows, bad, one_offs = [], [], []
    for i, r in enumerate(raw_rows, start=2):
        if not any((v or "").strip() for v in r.values() if isinstance(v, str)):
            continue
        try:
            d = datetime.datetime.strptime((r.get(date_col) or "").strip(), fmt).date()
        except (ValueError, TypeError):
            bad.append((i, f"date '{r.get(date_col)}' does not match {fmt}"))
            continue
        try:
            if mode == "signed":
                amt = parse_amount(r.get(amount_col))
                if amt is None:
                    raise ValueError("empty amount")
            else:
                out = parse_amount(r.get(debit_col)) or D(0)
                inn = parse_amount(r.get(credit_col)) or D(0)
                amt = abs(inn) - abs(out)
            bal = parse_amount(r.get(balance_col)) if balance_col else None
        except ValueError as exc:
            bad.append((i, f"amount or balance unreadable ({exc})"))
            continue
        tag_text = " ".join((r.get(c) or "") for c in tag_cols).lower()
        row = {"line": i, "date": d, "amount": amt, "balance": bal}
        if any(m in tag_text for m in markers):
            one_offs.append(row)
        rows.append(row)
    if not rows:
        return blocked("no row could be read; check the date and amount columns")

    fails, unverified, notes = [], [], []
    print(f"file: {path.name}  rows read: {len(rows)}  unreadable: {len(bad)}  date format: {fmt}  amounts: {mode}")
    print(f"columns: date={date_col}" + (f" amount={amount_col}" if amount_col else f" debit={debit_col} credit={credit_col}")
          + (f" balance={balance_col}" if balance_col else "") + (f" tags={','.join(tag_cols)}" if tag_cols else ""))
    for line, why in bad[:20]:
        print(f"  unreadable line {line}: {why}")
    if len(bad) > 20:
        print(f"  ... and {len(bad) - 20} more unreadable lines")
    if bad:
        unverified.append(f"{len(bad)} row(s) could not be read")

    # Balance check, in date order (exports may list newest first).
    ordered = list(rows)
    if ordered[0]["date"] > ordered[-1]["date"]:
        ordered.reverse()
    ordered.sort(key=lambda r: r["date"])
    if balance_col:
        with_bal = [r for r in ordered if r["balance"] is not None]
        if bad:
            notes.append("balance check not run: some rows could not be read, so the chain is broken")
            unverified.append("balance check not run because rows were unreadable")
        elif len(with_bal) != len(ordered):
            notes.append("balance check not run: some rows have no balance")
            unverified.append("balance check not run: some rows have no balance")
        else:
            breaks = []
            for prev, cur in zip(ordered, ordered[1:]):
                if prev["balance"] + cur["amount"] != cur["balance"]:
                    breaks.append(cur)
            if breaks:
                for b in breaks[:10]:
                    print(f"  balance does not add up at line {b['line']} ({b['date']}): "
                          f"expected {money(ordered[ordered.index(b) - 1]['balance'] + b['amount'])}, file says {money(b['balance'])}")
                fails.append(f"{len(breaks)} balance(s) do not equal the previous balance plus the row's amount")
            else:
                opening = ordered[0]["balance"] - ordered[0]["amount"]
                print(f"balance check: opening {money(opening)} + {len(ordered)} rows = closing "
                      f"{money(ordered[-1]['balance'])}, every row adds up")

    # Cash now.
    if args.cash_now is not None:
        try:
            cash = parse_amount(args.cash_now)
        except ValueError:
            return blocked(f"--cash-now '{args.cash_now}' is not a number")
        src = "--cash-now"
        if balance_col and ordered[-1]["balance"] is not None:
            notes.append(f"--cash-now used; last balance in the file is {money(ordered[-1]['balance'])}")
    elif balance_col and ordered[-1]["balance"] is not None:
        cash, src = ordered[-1]["balance"], f"last balance in the file ({ordered[-1]['date']}, line {ordered[-1]['line']})"
    else:
        return blocked("no cash figure: the file has no balance column; pass --cash-now with today's cash")

    # Months.
    last_date = ordered[-1]["date"]
    if args.as_of:
        try:
            as_of = datetime.date.fromisoformat(args.as_of)
        except ValueError:
            return blocked(f"--as-of '{args.as_of}' is not YYYY-MM-DD")
        later = [r for r in ordered if r["date"] > as_of]
        if later:
            notes.append(f"{len(later)} row(s) after --as-of {as_of} left out")
            if src.startswith("last balance"):
                # Cash is the balance on the as-of date, not the last row of the file.
                upto = [r for r in ordered if r["date"] <= as_of and r["balance"] is not None]
                if not upto:
                    return blocked(f"no balance on or before --as-of {as_of}; pass --cash-now")
                cash = upto[-1]["balance"]
                src = f"last balance on or before --as-of ({upto[-1]['date']}, line {upto[-1]['line']})"
    else:
        as_of = last_date
    first_date = ordered[0]["date"]
    all_months = months_between(first_date, as_of)
    full = list(all_months)
    if as_of.day != calendar.monthrange(as_of.year, as_of.month)[1]:
        partial_last = full.pop()
        notes.append(f"{partial_last} left out: partial month (as of {as_of})")
    if full and first_date.day != 1:
        notes.append(f"{full[0]} left out: the export starts on {first_date}, not the 1st")
        full.pop(0)

    one_off_lines = {r["line"] for r in one_offs}
    by_month = {m: {"in": D(0), "out": D(0), "rows": 0} for m in all_months}
    for r in ordered:
        if r["date"] > as_of or r["line"] in one_off_lines:
            continue
        b = by_month.setdefault(month_key(r["date"]), {"in": D(0), "out": D(0), "rows": 0})
        b["rows"] += 1
        if r["amount"] >= 0:
            b["in"] += r["amount"]
        else:
            b["out"] += r["amount"]
    if one_offs:
        print(f"one-off rows left out of burn ({len(one_offs)}):")
        for r in one_offs:
            print(f"  line {r['line']} {r['date']} {money(r['amount'])}")

    used = full[-window:]
    print(f"\nfull months found: {len(full)}; window: last {window}; months used: {', '.join(used) or 'none'}")
    print(f"  {'month':8} {'money in':>14} {'money out':>14} {'net':>14} rows")
    for m in all_months:
        b = by_month[m]
        flag = " (used)" if m in used else ("" if m in full else " (left out)")
        print(f"  {m:8} {money(b['in']):>14} {money(b['out']):>14} {money(b['in'] + b['out']):>14} {b['rows']:>4}{flag}")

    gaps_in = [m for m in used if by_month[m]["rows"] == 0]
    gaps_out = [m for m in full if m not in used and by_month[m]["rows"] == 0]
    if gaps_in:
        unverified.append(f"month(s) with no rows inside the window: {', '.join(gaps_in)}")
    if gaps_out:
        notes.append(f"month(s) with no rows outside the window: {', '.join(gaps_out)}")
    if len(full) < min_months:
        unverified.append(f"only {len(full)} full month(s); at least {min_months} needed")
    if len(used) < window and len(full) >= min_months:
        notes.append(f"only {len(used)} full months available for a {window}-month window")

    result = {"file": str(path), "as_of": str(as_of), "cash_now": str(cash), "cash_source": src,
              "months_used": used, "unreadable_lines": [b[0] for b in bad],
              "one_off_lines": sorted(one_off_lines)}
    runway = None
    print(f"\ncash now: {money(cash)} (from {src})")
    if used:
        net = sum((by_month[m]["in"] + by_month[m]["out"] for m in used), D(0))
        avg = (net / len(used)).quantize(D("0.01"))
        result["average_monthly_net"] = str(avg)
        print(f"average monthly net over {len(used)} month(s): {money(avg)}")
        if cash <= 0:
            fails.append(f"cash now is {money(cash)}: no runway left")
            runway = D(0)
        elif avg >= 0:
            print("burn: none. Money in covers money out over the window: no run-out date")
            result["runway_months"] = None
            result["run_out_date"] = None
        else:
            burn = -avg
            runway = (cash / burn).quantize(D("0.1"), rounding=decimal.ROUND_DOWN)
            out_date = add_months(as_of, cash / burn, days_per_month)
            result.update({"monthly_burn": str(burn), "runway_months": str(runway), "run_out_date": str(out_date)})
            tag = " (UNVERIFIED, see below)" if unverified else ""
            print(f"monthly burn: {money(burn)}")
            print(f"runway: {runway} months{tag}")
            print(f"cash runs out around: {out_date}{tag}")
    else:
        print("no full month to average: runway not computed")

    if args.floor is not None:
        try:
            floor = D(args.floor)
        except decimal.InvalidOperation:
            return blocked(f"--floor '{args.floor}' is not a number")
        if runway is not None and runway < floor:
            if unverified:
                notes.append(f"runway {runway} is below the floor of {floor} months, but the figure is unverified")
            else:
                fails.append(f"runway {runway} months is below the floor of {floor} months")

    unverified_defaults = [k for k, v in defaults.items() if not v.get("verified")]
    if unverified_defaults:
        print(f"\nnote: these settings are conventions, not sourced facts: {', '.join(unverified_defaults)}")
    for n in notes:
        print(f"note: {n}")
    for u in unverified:
        print(f"not verified: {u}")
    for f in fails:
        print(f"finding: {f}")

    if fails:
        state, code = f"fail: {fails[0]}", 1
    elif unverified:
        state, code = f"not verified: {unverified[0]}" + (f" (and {len(unverified) - 1} more)" if len(unverified) > 1 else ""), 2
    elif runway is None and used:
        state, code = "pass: no net burn, no run-out date", 0
    else:
        state, code = f"pass: {runway} months of runway", 0
    result["result"] = state
    if args.json:
        try:
            with open(args.json, "x", encoding="utf-8") as fh:
                json.dump(result, fh, indent=2)
            print(f"wrote {args.json}")
        except OSError as exc:
            print(f"could not write {args.json}: {exc}")
    print(f"RESULT {state}")
    return code


if __name__ == "__main__":
    sys.exit(main())
