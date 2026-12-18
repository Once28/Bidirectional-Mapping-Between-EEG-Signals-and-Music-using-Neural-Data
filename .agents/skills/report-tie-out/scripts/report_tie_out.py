#!/usr/bin/env python3
"""Tie a financial report's lines and totals back to a trial balance or ledger. Read-only.

  report_tie_out.py --report report.csv --source tb.csv --mapping mapping.csv
  report_tie_out.py --report report.md  --source ledger.csv --mapping mapping.csv --totals totals.csv
  report_tie_out.py --report report.csv --source tb.csv --mapping mapping.csv --column FY2026 \\
                    --cross-foot "Total=Q1,Q2,Q3,Q4" --scale 1000 --decimals 0 --tolerance 1

Inputs
  --report    the report as a CSV, or a Markdown file holding one pipe table. The first column is the line
              label (or --label NAME); every other column whose cells are numbers is an amount column.
              Blank-amount rows (headings) are skipped. "(300)" and "-300" are both negative; "1,200" and
              "$1,200" are read as 1200.
  --source    a trial balance (one row per account) or a ledger (many rows per account); amounts are
              summed per account. Amount is a balance/amount column, or debit minus credit.
              Columns are found by common names; --account-col and --amount-col name them otherwise.
  --mapping   CSV with columns account, line and optional sign (1 or -1, to show credits as positive).
              An account ending in * matches every account that starts with the text before it (41*).
              A line of EXCLUDE leaves an account out on purpose (a balance sheet account in a P&L tie-out).
  --totals    optional CSV with columns line, parts: a subtotal or total row and the rows it adds up,
              separated by ";" with a leading "-" to subtract, e.g.  Gross profit,Revenue;-Cost of sales

What it checks
  tie-out     each mapped report line in --column (default: the first amount column) equals the sum of its
              accounts in the source x sign, divided by --scale and rounded to --decimals
  coverage    every source account with a non-zero balance is mapped exactly once; every mapped line is in
              the report; report lines with amounts and no mapping or totals rule are listed as not verified
  footing     each --totals row equals the sum of its parts, in every amount column
  cross-foot  with --cross-foot TOTAL=A,B,C (or just TOTAL: all other amount columns), on every row
  balance     whether the source nets to zero (a warning only; checking the ledger is ledger-balance's job)

It checks arithmetic against the user's own mapping. It does not check presentation against any accounting
standard (not IFRS, not US GAAP). Not accounting or audit advice; a qualified accountant signs off.

Exit codes: 0 = pass, 1 = fail (a line or total that does not tie, an unmapped or twice-mapped account,
            a mapped line missing from the report), 2 = not verified (unreadable amounts, report lines that
            could not be tied) or blocked (a missing file, columns it cannot find, an empty table).
            The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
DEFAULTS = HERE.parent / "references" / "defaults.json"

ACCOUNT = ["account", "account_code", "account_no", "account_number", "acct", "gl_account", "gl_code", "code"]
AMOUNT = ["balance", "closing_balance", "ending_balance", "net", "amount", "net_amount", "value"]
DEBIT = ["debit", "dr", "debits"]
CREDIT = ["credit", "cr", "credits"]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def label_key(text):
    return re.sub(r"\s+", " ", str(text).replace("*", "").replace("_", " ")).strip().lower()


def money(text):
    """Decimal, None for blank or a dash, ValueError when unreadable."""
    if text is None:
        return None
    s = str(text).strip().replace("**", "")
    if s in ("", "-", "—", "–"):
        return None
    neg = False
    while True:  # peel currency marks, brackets and a leading minus in any order: "$(1,200)", "-$300"
        before = s
        s = re.sub(r"^[^\d\-\.\(]+", "", s)
        s = re.sub(r"[^\d\.\)]+$", "", s)
        if s.startswith("(") and s.endswith(")"):
            neg, s = not neg, s[1:-1]
        elif s.startswith("-"):
            neg, s = not neg, s[1:]
        if s == before:
            break
    s = s.replace(",", "").replace(" ", "")
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    return -value if neg else value


def fmt(d):
    return f"{d:,}"


def read_table(path):
    """Return (headers, rows as lists) from a CSV or a Markdown pipe table."""
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() in (".md", ".markdown") or text.lstrip().startswith("|"):
        rows = []
        for ln in text.splitlines():
            s = ln.strip()
            if not s.startswith("|"):
                if rows:
                    break
                continue
            cells = [c.strip() for c in s.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            rows.append(cells)
        if not rows:
            return [], []
        return rows[0], rows[1:]
    rows = list(csv.reader(text.splitlines()))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return [], []
    return [h.strip() for h in rows[0]], rows[1:]


def find(headers, names, given=None):
    normed = {norm(h): h for h in headers}
    if given:
        if given in headers:
            return given
        return normed.get(norm(given))
    for n in names:
        if n in normed:
            return normed[n]
    return None


def load_defaults():
    try:
        data = json.loads(DEFAULTS.read_text())
        return Decimal(str(data["tolerance"]["value"]))
    except Exception:
        return Decimal("0")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", required=True, type=pathlib.Path, help="report as .csv or .md table")
    ap.add_argument("--source", required=True, type=pathlib.Path, help="trial balance or ledger .csv")
    ap.add_argument("--mapping", required=True, type=pathlib.Path, help="account,line[,sign] .csv")
    ap.add_argument("--totals", type=pathlib.Path, help="line,parts .csv for subtotals and totals")
    ap.add_argument("--label", help="report label column (default: the first column)")
    ap.add_argument("--column", help="report amount column that ties to the source (default: the first)")
    ap.add_argument("--cross-foot", dest="cross", help="TOTAL=A,B,C or TOTAL (all other amount columns)")
    ap.add_argument("--account-col", help="source account column")
    ap.add_argument("--amount-col", help="source amount or balance column")
    ap.add_argument("--scale", default="1", help="report unit: 1000 for a report in thousands (default 1)")
    ap.add_argument("--decimals", type=int, default=2, help="decimals the report is rounded to (default 2)")
    ap.add_argument("--tolerance", help="largest difference accepted as rounding (default from references)")
    args = ap.parse_args()

    for p in (args.report, args.source, args.mapping, args.totals):
        if p is not None and not p.exists():
            print(f"blocked: {p} does not exist")
            return 2
    try:
        scale = Decimal(args.scale)
        tol = Decimal(args.tolerance) if args.tolerance is not None else load_defaults()
        if scale <= 0 or tol < 0:
            raise InvalidOperation
    except InvalidOperation:
        print("blocked: --scale must be a positive number and --tolerance zero or more")
        return 2
    quant = Decimal(1).scaleb(-args.decimals)

    fails, unverified, warns, infos = [], [], [], []

    # report
    headers, rows = read_table(args.report)
    if not headers or not rows:
        print(f"blocked: no table found in {args.report}")
        return 2
    label_col = headers.index(find(headers, [], args.label)) if args.label else 0
    if args.label and find(headers, [], args.label) is None:
        print(f"blocked: no column {args.label!r} in the report; columns seen: {', '.join(headers)}")
        return 2
    amount_cols = []
    for i, h in enumerate(headers):
        if i == label_col:
            continue
        cells = [r[i] for r in rows if i < len(r) and r[i].strip()]
        good = 0
        for c in cells:
            try:
                if money(c) is not None:
                    good += 1
            except ValueError:
                pass
        if cells and good >= max(1, len(cells) // 2):
            amount_cols.append(i)
    if not amount_cols:
        print(f"blocked: no amount columns in the report; columns seen: {', '.join(headers)}")
        return 2
    if args.column:
        tie_col = find(headers, [], args.column)
        if tie_col is None:
            print(f"blocked: no column {args.column!r} in the report; columns seen: {', '.join(headers)}")
            return 2
        tie_idx = headers.index(tie_col)
    else:
        tie_idx = amount_cols[0]
    report = {}  # key -> (label, {col index: Decimal or None})
    order = []
    for n, r in enumerate(rows, 2):
        label = r[label_col].replace("**", "").strip() if label_col < len(r) else ""
        if not label:
            continue
        vals, has = {}, False
        for i in amount_cols:
            cell = r[i] if i < len(r) else ""
            try:
                vals[i] = money(cell)
            except ValueError:
                vals[i] = None
                unverified.append(f"{label!r} column {headers[i]}: unreadable amount {cell!r}")
            has = has or vals[i] is not None or (i < len(r) and r[i].strip() != "")
        if not has:
            continue
        key = label_key(label)
        if key in report:
            fails.append(f"report line {label!r} appears twice (row {n}); a line can be tied only once")
            continue
        report[key] = (label, vals)
        order.append(key)
    print(f"report: {args.report.name}, {len(order)} lines with amounts, amount columns "
          f"{', '.join(headers[i] for i in amount_cols)}; tie-out column {headers[tie_idx]}")

    # source
    sh, srows = read_table(args.source)
    acc = find(sh, ACCOUNT, args.account_col)
    amt = find(sh, AMOUNT, args.amount_col)
    dr, cr = find(sh, DEBIT), find(sh, CREDIT)
    if acc is None or (amt is None and not (dr and cr)):
        print(f"blocked: cannot find the account and amount (or debit and credit) columns in {args.source.name}; "
              f"columns seen: {', '.join(sh)}; name them with --account-col and --amount-col")
        return 2
    ai = sh.index(acc)
    balances, seen_rows = {}, 0
    for n, r in enumerate(srows, 2):
        a = r[ai].strip() if ai < len(r) else ""
        if not a:
            continue
        try:
            if amt is not None:
                v = money(r[sh.index(amt)] if sh.index(amt) < len(r) else "") or Decimal(0)
            else:
                v = (money(r[sh.index(dr)]) or Decimal(0)) - (money(r[sh.index(cr)]) or Decimal(0))
        except (ValueError, IndexError):
            unverified.append(f"source row {n} account {a}: unreadable amount")
            continue
        balances[a] = balances.get(a, Decimal(0)) + v
        seen_rows += 1
    if not balances:
        print(f"blocked: no account rows found in {args.source.name}")
        return 2
    kind = "ledger" if seen_rows > len(balances) else "trial balance"
    net = sum(balances.values())
    print(f"source: {args.source.name} read as a {kind}, {seen_rows} rows, {len(balances)} accounts, "
          f"{'balance' if amt else 'debit - credit'}")
    if net != 0:
        warns.append(f"the source does not net to zero (off by {fmt(net)}); check it with ledger-balance if installed")

    # mapping
    mh, mrows = read_table(args.mapping)
    macc, mline, msign = find(mh, ACCOUNT), find(mh, ["line", "report_line", "caption", "maps_to", "line_item"]), \
        find(mh, ["sign", "flip", "multiplier"])
    if macc is None or mline is None:
        print(f"blocked: the mapping needs account and line columns; columns seen: {', '.join(mh)}")
        return 2
    exact, wild = {}, []
    for n, r in enumerate(mrows, 2):
        a = r[mh.index(macc)].strip() if mh.index(macc) < len(r) else ""
        line = r[mh.index(mline)].strip() if mh.index(mline) < len(r) else ""
        if not a or not line:
            continue
        sign = Decimal(1)
        if msign is not None and mh.index(msign) < len(r) and r[mh.index(msign)].strip():
            try:
                sign = Decimal(r[mh.index(msign)].strip())
            except InvalidOperation:
                print(f"blocked: mapping row {n} sign {r[mh.index(msign)]!r} is not 1 or -1")
                return 2
        if a.endswith("*"):
            wild.append((a[:-1], line, sign))
        elif a in exact:
            fails.append(f"account {a} is mapped twice in the mapping ({exact[a][0]!r} and {line!r})")
        else:
            exact[a] = (line, sign)
    excluded = 0
    targets = {}  # line key -> list of (account, signed balance)
    for a, bal in sorted(balances.items()):
        hits = []
        if a in exact:
            hits.append(exact[a])
        hits += [(line, s) for p, line, s in wild if a.startswith(p) and a not in exact]
        if not hits:
            if bal != 0:
                fails.append(f"account {a} (balance {fmt(bal)}) is not in the mapping; its amount is in no report line")
            continue
        if len(hits) > 1:
            fails.append(f"account {a} matches more than one mapping rule ({', '.join(repr(h[0]) for h in hits)})")
            continue
        line, s = hits[0]
        if line.strip().upper() == "EXCLUDE":
            excluded += 1
            continue
        targets.setdefault(label_key(line), []).append((a, bal * s))
    for line, _ in list(exact.values()) + [(w[1], w[2]) for w in wild]:
        if line.strip().upper() != "EXCLUDE":
            targets.setdefault(label_key(line), [])
    print(f"mapping: {args.mapping.name}, {len(exact)} accounts and {len(wild)} prefix rules to "
          f"{len(targets)} report lines; {excluded} account(s) excluded on purpose")

    # tie-out
    tied = 0
    for key, parts in sorted(targets.items()):
        if key not in report:
            amount = sum((p[1] for p in parts), Decimal(0))
            if parts and amount != 0:
                fails.append(f"mapped line {key!r} (source {fmt(amount)}) is not in the report")
            elif parts:
                infos.append(f"mapped line {key!r} is not in the report; its accounts total zero")
            continue
        label, vals = report[key]
        got = vals.get(tie_idx)
        expect = (sum((p[1] for p in parts), Decimal(0)) / scale).quantize(quant, ROUND_HALF_UP)
        if got is None:
            unverified.append(f"{label!r}: no amount in column {headers[tie_idx]}")
            continue
        diff = got - expect
        accts = ", ".join(p[0] for p in parts) or "no accounts in the source"
        if diff == 0:
            tied += 1
        elif abs(diff) <= tol:
            tied += 1
            infos.append(f"{label!r}: {fmt(got)} vs source {fmt(expect)}, rounding difference {fmt(diff)}")
        else:
            fails.append(f"{label!r} does not tie: report {fmt(got)}, source {fmt(expect)} "
                         f"(accounts {accts}), off by {fmt(diff)}")

    # footing
    rules = {}
    if args.totals:
        th, trows = read_table(args.totals)
        tl, tp = find(th, ["line", "total", "row", "label"]), find(th, ["parts", "components", "sum_of", "formula"])
        if tl is None or tp is None:
            print(f"blocked: the totals file needs line and parts columns; columns seen: {', '.join(th)}")
            return 2
        for r in trows:
            line = r[th.index(tl)].strip() if th.index(tl) < len(r) else ""
            parts = r[th.index(tp)].strip() if th.index(tp) < len(r) else ""
            if line and parts:
                rules[label_key(line)] = (line, [p.strip() for p in parts.split(";") if p.strip()])
    footed = 0
    for key, (line, parts) in rules.items():
        if key not in report:
            fails.append(f"total line {line!r} is not in the report")
            continue
        label, vals = report[key]
        missing = [p.lstrip("-").strip() for p in parts if label_key(p.lstrip("-")) not in report]
        if missing:
            fails.append(f"{label!r}: its parts {', '.join(repr(m) for m in missing)} are not in the report")
            continue
        for i in amount_cols:
            total, gap = Decimal(0), False
            for p in parts:
                sign = -1 if p.startswith("-") else 1
                v = report[label_key(p.lstrip("-"))][1].get(i)
                if v is None:
                    gap = True
                    break
                total += sign * v
            got = vals.get(i)
            if gap or got is None:
                unverified.append(f"{label!r} column {headers[i]}: a part or the total has no amount; footing not checked")
                continue
            diff = got - total
            if diff == 0:
                footed += 1
            elif abs(diff) <= tol:
                footed += 1
                infos.append(f"{label!r} column {headers[i]}: foots to {fmt(total)}, rounding difference {fmt(diff)}")
            else:
                fails.append(f"{label!r} column {headers[i]} does not foot: shows {fmt(got)}, "
                             f"parts add to {fmt(total)}, off by {fmt(diff)}")

    # lines that nothing ties
    for key in order:
        if key not in targets and key not in rules:
            unverified.append(f"{report[key][0]!r}: no mapping and no totals rule, so it was not tied")

    # cross-footing
    crossed = 0
    if args.cross:
        name, _, rest = args.cross.partition("=")
        tcol = find(headers, [], name.strip())
        if tcol is None or headers.index(tcol) not in amount_cols:
            print(f"blocked: --cross-foot total column {name.strip()!r} is not an amount column; "
                  f"amount columns: {', '.join(headers[i] for i in amount_cols)}")
            return 2
        tidx = headers.index(tcol)
        if rest.strip():
            idxs = []
            for c in rest.split(","):
                h = find(headers, [], c.strip())
                if h is None or headers.index(h) not in amount_cols:
                    print(f"blocked: --cross-foot column {c.strip()!r} is not an amount column")
                    return 2
                idxs.append(headers.index(h))
        else:
            idxs = [i for i in amount_cols if i != tidx]
        for key in order:
            label, vals = report[key]
            if vals.get(tidx) is None or any(vals.get(i) is None for i in idxs):
                unverified.append(f"{label!r}: a blank cell, cross-footing not checked")
                continue
            total = sum((vals[i] for i in idxs), Decimal(0))
            diff = vals[tidx] - total
            if diff == 0:
                crossed += 1
            elif abs(diff) <= tol:
                crossed += 1
                infos.append(f"{label!r}: cross-foots to {fmt(total)}, rounding difference {fmt(diff)}")
            else:
                fails.append(f"{label!r} does not cross-foot: {headers[tidx]} shows {fmt(vals[tidx])}, "
                             f"{' + '.join(headers[i] for i in idxs)} = {fmt(total)}, off by {fmt(diff)}")

    print(f"tie-out: {tied} of {len([k for k in targets if k in report])} mapped lines tie to the source "
          f"(scale {args.scale}, {args.decimals} decimals, tolerance {tol})")
    print(f"footing: {footed} total cells foot" if rules else "footing: no --totals file, subtotals not checked")
    if args.cross:
        print(f"cross-foot: {crossed} of {len(order)} rows cross-foot")
    print("checked against the mapping and arithmetic only; no accounting standard (IFRS, US GAAP) is applied. "
          "Not accounting or audit advice; a qualified accountant signs off.")
    for m in infos:
        print(f"INFO {m}")
    for m in warns:
        print(f"WARN {m}")
    for m in unverified:
        print(f"NOT VERIFIED {m}")
    for m in fails:
        print(f"FAIL {m}")
    if fails:
        extra = f"; {len(unverified)} not verified" if unverified else ""
        print(f"RESULT fail: {len(fails)} problem(s){extra}")
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked")
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
