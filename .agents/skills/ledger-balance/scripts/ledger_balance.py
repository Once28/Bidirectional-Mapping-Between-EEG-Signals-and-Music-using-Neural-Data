#!/usr/bin/env python3
"""Check a general ledger by double-entry arithmetic: every journal entry balances, the trial balance ties to the
ledger, and no line is posted to an unknown or inactive account or into a closed period. Read-only.

  ledger_balance.py journal.csv --accounts accounts.csv --trial-balance tb.csv --closed-through 2026-09-30
  ledger_balance.py journal.csv --accounts coa.csv --trial-balance tb.csv --closed-period 2026-10 --as-of 2026-11-30
  ledger_balance.py journal.csv --skip tb,accounts,periods          only the per-entry debit = credit check
  ledger_balance.py journal.csv --map entry="JE #" --map account="GL code" ...

Journal (CSV, one row per journal line). Columns are found by common names:
  entry     the journal entry id (lines with the same id form one entry)
  date      the posting date, YYYY-MM-DD unless --date-format is given
  account   the account code
  debit, credit   two amount columns, or one signed "amount" column (positive = debit, negative = credit)
  currency  optional; an entry with more than one currency cannot be balanced and is not verified

What it checks:
  entries   per entry, total debits = total credits (difference above --tolerance fails)
  accounts  every line's account is in --accounts (chart of accounts CSV: account, optional name, optional
            active yes/no); a line on an unknown account fails, a line on an inactive account fails
  periods   no line is dated on or before --closed-through, or inside a --closed-period YYYY-MM (repeatable)
  tb        --trial-balance CSV (account plus debit/credit columns, or one signed balance column): each account's
            balance equals the ledger net (debits - credits) of the journal lines up to --as-of; accounts on
            only one side with a non-zero amount fail; the trial balance's own debits = credits
Warnings (do not fail): single-line entries, a line with both a debit and a credit, negative amounts in a debit
or credit column, an entry whose lines carry different dates.

A check with no input given is not verified, unless it is named in --skip; skipped checks are listed as skipped.
The ledger must hold the opening balances (as entries) when the trial balance is a closing balance.

It checks arithmetic against your own chart of accounts and lock dates. Rule set: double-entry arithmetic only;
it does not check against GAAP, IFRS or any other accounting standard. Not accounting or audit advice; a
qualified accountant signs off.

Exit codes: 0 = pass, 1 = fail (an unbalanced entry, an unknown or inactive account, a posting in a closed period,
            a trial balance that does not tie),
            2 = not verified (an unreadable amount, a mixed-currency entry, a check with no input) or blocked
                (no journal, columns it cannot map). The last line printed is the result.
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
DEFAULTS_FILE = HERE.parent / "references" / "defaults.json"

ALIASES = {
    "entry": ["entry", "entry_id", "journal_id", "je", "je_id", "je_no", "journal_entry", "journal_no", "voucher",
              "voucher_no", "document_no", "doc_no", "transaction_id", "txn_id"],
    "date": ["date", "posting_date", "post_date", "gl_date", "entry_date", "transaction_date"],
    "account": ["account", "account_code", "account_no", "account_number", "acct", "gl_account", "gl_code", "code"],
    "debit": ["debit", "dr", "debit_amount"],
    "credit": ["credit", "cr", "credit_amount"],
    "amount": ["amount", "signed_amount", "net", "value"],
    "currency": ["currency", "ccy", "curr"],
}
COA_ALIASES = {
    "account": ALIASES["account"],
    "name": ["name", "account_name", "description", "title"],
    "active": ["active", "status", "is_active", "enabled"],
}
TB_ALIASES = {
    "account": ALIASES["account"],
    "debit": ["debit", "dr", "debit_balance", "debits"],
    "credit": ["credit", "cr", "credit_balance", "credits"],
    "balance": ["balance", "net", "amount", "closing_balance", "net_balance"],
}
CHECKS = ["entries", "accounts", "periods", "tb"]
INACTIVE = {"no", "n", "false", "0", "inactive", "closed", "blocked", "disabled"}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def money(text):
    """Parse an amount; None if empty, ValueError if unreadable. (1,234.50) means -1234.50."""
    if text is None:
        return None
    s = str(text).strip()
    if s in ("", "-"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()").replace(" ", "")
    s = re.sub(r"^[^\d\-\.]+", "", s)
    if "," in s:
        # only 1,234.50-style thousands separators; "1.234,50" or "12,5" would be misread, so refuse them
        if not re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d*)?", s):
            raise ValueError(text)
        s = s.replace(",", "")
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    if not d.is_finite():
        raise ValueError(text)
    return -d if neg else d


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)
        return reader.fieldnames or [], rows


def find_columns(headers, aliases, mapping):
    """canonical -> header actually in the file."""
    by_norm = {norm(h): h for h in headers if h is not None}
    found = {}
    for canon, names in aliases.items():
        if canon in mapping:
            if mapping[canon] in headers:
                found[canon] = mapping[canon]
            continue
        for n in names:
            if n in by_norm:
                found[canon] = by_norm[n]
                break
    return found


def load_defaults():
    try:
        data = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))
        return {k: v for k, v in data.items() if isinstance(v, dict) and "value" in v}
    except (OSError, ValueError):
        return {}


def fmt(d):
    return f"{d:,.2f}" if d == d.quantize(Decimal("0.01")) else f"{d:,}"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("journal", help="CSV of journal lines, one row per line")
    p.add_argument("--accounts", help="chart of accounts CSV: account, optional name, optional active")
    p.add_argument("--trial-balance", help="trial balance CSV: account plus debit/credit, or a signed balance")
    p.add_argument("--closed-through", help="lock date: lines dated on or before it are in a closed period")
    p.add_argument("--closed-period", action="append", default=[], metavar="YYYY-MM",
                   help="a closed month (repeatable)")
    p.add_argument("--as-of", help="compare the trial balance with journal lines dated up to this date")
    p.add_argument("--skip", default="", help="comma list of checks not asked for: accounts, periods, tb")
    p.add_argument("--tolerance", help="largest difference accepted (default from references/defaults.json, 0.00)")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER",
                   help="name a journal column the script missed (repeatable): " + ", ".join(ALIASES))
    p.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the dates (default %%Y-%%m-%%d)")
    args = p.parse_args()

    defaults = load_defaults()
    skip = {s.strip() for s in args.skip.split(",") if s.strip()}
    bad_skip = skip - set(CHECKS[1:])
    if bad_skip:
        print(f"blocked: --skip {', '.join(sorted(bad_skip))} is not one of: accounts, periods, tb")
        return 2
    try:
        tol_text = args.tolerance if args.tolerance is not None else str(defaults.get("tolerance", {}).get("value", "0.00"))
        tol = abs(Decimal(tol_text))
    except InvalidOperation:
        print(f"blocked: --tolerance {args.tolerance!r} is not a number")
        return 2
    mapping = {}
    for m in args.map:
        if "=" not in m or m.split("=", 1)[0].strip() not in ALIASES:
            print(f"blocked: --map {m!r} is not CANON=HEADER with CANON one of: {', '.join(ALIASES)}")
            return 2
        k, v = m.split("=", 1)
        mapping[k.strip()] = v.strip()

    def parse_date(text):
        return datetime.datetime.strptime(str(text).strip(), args.date_format).date()

    try:
        lock = datetime.date.fromisoformat(args.closed_through) if args.closed_through else None
        as_of = datetime.date.fromisoformat(args.as_of) if args.as_of else None
        closed_months = set()
        for cp in args.closed_period:
            datetime.datetime.strptime(cp, "%Y-%m")
            closed_months.add(cp)
    except ValueError as exc:
        print(f"blocked: a date option is not YYYY-MM-DD (or YYYY-MM for --closed-period): {exc}")
        return 2

    src = pathlib.Path(args.journal)
    if not src.is_file():
        print(f"blocked: journal {src} does not exist or is not a file")
        return 2
    for label, path in (("--accounts", args.accounts), ("--trial-balance", args.trial_balance)):
        if path and not pathlib.Path(path).is_file():
            print(f"blocked: {label} {path} does not exist or is not a file")
            return 2
    headers, rows = read_csv(src)
    if not rows:
        print(f"blocked: {src} has no journal lines")
        return 2
    cols = find_columns(headers, ALIASES, mapping)
    missing = [c for c in ("entry", "account") if c not in cols]
    if "amount" not in cols and not ("debit" in cols and "credit" in cols):
        missing.append("debit and credit (or a signed amount)")
    if missing:
        print(f"columns seen: {', '.join(headers)}")
        print(f"blocked: cannot find the column(s) {', '.join(missing)}; name them with --map CANON=HEADER")
        return 2
    use_dc = "debit" in cols and "credit" in cols
    print(f"journal: {src} ({len(rows)} lines); columns: " +
          ", ".join(f"{k}={v}" for k, v in cols.items()) + (" (debit/credit)" if use_dc else " (signed amount)"))
    print(f"tolerance: {fmt(tol)}")

    fails, notver, warns, skipped = [], [], [], []
    entries = {}
    order = []
    lines = []  # (row number, entry, account, date or None, net)
    for i, r in enumerate(rows, start=2):
        eid = (r.get(cols["entry"]) or "").strip()
        acct = (r.get(cols["account"]) or "").strip()
        if not eid:
            notver.append(f"row {i}: no entry id; line not checked")
            continue
        if eid not in entries:
            entries[eid] = {"dr": Decimal(0), "cr": Decimal(0), "n": 0, "dates": set(), "ccy": set(), "bad": False}
            order.append(eid)
        e = entries[eid]
        e["n"] += 1
        try:
            if use_dc:
                dr = money(r.get(cols["debit"])) or Decimal(0)
                cr = money(r.get(cols["credit"])) or Decimal(0)
                if dr and cr:
                    warns.append(f"{eid} row {i}: both a debit ({fmt(dr)}) and a credit ({fmt(cr)}) on one line")
                if dr < 0 or cr < 0:
                    warns.append(f"{eid} row {i}: negative amount in a debit or credit column")
            else:
                a = money(r.get(cols["amount"])) or Decimal(0)
                dr, cr = (a, Decimal(0)) if a >= 0 else (Decimal(0), -a)
        except ValueError as exc:
            notver.append(f"{eid} row {i}: amount {exc.args[0]!r} is unreadable; entry {eid} not checked")
            e["bad"] = True
            continue
        e["dr"] += dr
        e["cr"] += cr
        d = None
        if "date" in cols:
            raw = (r.get(cols["date"]) or "").strip()
            if raw:
                try:
                    d = parse_date(raw)
                    e["dates"].add(d)
                except ValueError:
                    notver.append(f"{eid} row {i}: date {raw!r} is unreadable")
        if "currency" in cols:
            c = (r.get(cols["currency"]) or "").strip().upper()
            if c:
                e["ccy"].add(c)
        if not acct:
            fails.append(f"{eid} row {i}: no account on the line")
        lines.append((i, eid, acct, d, dr - cr))

    # entries
    balanced = 0
    for eid in order:
        e = entries[eid]
        if e["bad"]:
            continue
        if len(e["ccy"]) > 1:
            notver.append(f"{eid}: lines in more than one currency ({', '.join(sorted(e['ccy']))}); cannot balance")
            continue
        diff = e["dr"] - e["cr"]
        if abs(diff) > tol:
            fails.append(f"{eid}: debits {fmt(e['dr'])} vs credits {fmt(e['cr'])}, off by {fmt(abs(diff))}")
        else:
            balanced += 1
            if diff:
                warns.append(f"{eid}: difference {fmt(abs(diff))} accepted within tolerance {fmt(tol)}")
        if e["n"] == 1:
            warns.append(f"{eid}: a single-line entry")
        if len(e["dates"]) > 1:
            warns.append(f"{eid}: lines carry different dates ({', '.join(str(d) for d in sorted(e['dates']))})")
    print(f"entries: {balanced} of {len(order)} balance (debits = credits)")

    # accounts
    if "accounts" in skip:
        skipped.append("accounts")
    elif not args.accounts:
        notver.append("accounts: no --accounts chart given; unknown accounts not checked (or --skip accounts)")
    else:
        ah, arows = read_csv(args.accounts)
        acols = find_columns(ah, COA_ALIASES, {})
        if "account" not in acols:
            print(f"accounts columns seen: {', '.join(ah)}")
            print("blocked: the chart of accounts has no account column")
            return 2
        inactive_marks = {str(v).lower() for v in defaults.get("inactive_markers", {}).get("value", [])} or INACTIVE
        chart = {}
        for r in arows:
            code = (r.get(acols["account"]) or "").strip()
            if code:
                act = (r.get(acols["active"]) or "").strip().lower() if "active" in acols else ""
                chart[code] = act not in inactive_marks
        if not chart:
            print("blocked: the chart of accounts has no accounts")
            return 2
        unknown, inactive = {}, {}
        for i, eid, acct, d, net in lines:
            if not acct:
                continue
            if acct not in chart:
                unknown.setdefault(acct, []).append(eid)
            elif not chart[acct]:
                inactive.setdefault(acct, []).append(eid)
        for acct, eids in sorted(unknown.items()):
            fails.append(f"account {acct}: not in the chart of accounts; used by {', '.join(dict.fromkeys(eids))}")
        for acct, eids in sorted(inactive.items()):
            fails.append(f"account {acct}: inactive in the chart; used by {', '.join(dict.fromkeys(eids))}")
        print(f"accounts: {len(chart)} in the chart; {len(unknown)} unknown and {len(inactive)} inactive used")

    # periods
    if "periods" in skip:
        skipped.append("periods")
    elif lock is None and not closed_months:
        notver.append("periods: no --closed-through or --closed-period given; closed periods not checked "
                      "(or --skip periods)")
    elif "date" not in cols:
        notver.append("periods: the journal has no date column; closed periods not checked")
    else:
        hits = {}
        undated = 0
        for i, eid, acct, d, net in lines:
            if d is None:
                undated += 1
                continue
            why = None
            if lock and d <= lock:
                why = f"on or before the lock date {lock}"
            elif d.strftime("%Y-%m") in closed_months:
                why = f"in closed period {d.strftime('%Y-%m')}"
            if why:
                hits.setdefault(eid, (d, why))
        for eid, (d, why) in hits.items():
            fails.append(f"{eid}: posted {d}, {why}")
        if undated:
            notver.append(f"periods: {undated} line(s) have no readable date")
        shown = ([f"through {lock}"] if lock else []) + sorted(closed_months)
        print(f"periods: closed {', '.join(shown)}; {len(hits)} entr{'y' if len(hits) == 1 else 'ies'} posted into them")

    # trial balance
    if "tb" in skip:
        skipped.append("tb")
    elif not args.trial_balance:
        notver.append("tb: no --trial-balance given; the tie to the ledger is not checked (or --skip tb)")
    else:
        th, trows = read_csv(args.trial_balance)
        tcols = find_columns(th, TB_ALIASES, {})
        if "account" not in tcols or not ("balance" in tcols or ("debit" in tcols and "credit" in tcols)):
            print(f"trial balance columns seen: {', '.join(th)}")
            print("blocked: the trial balance needs an account column and debit/credit (or a signed balance)")
            return 2
        tb = {}
        tb_dr = tb_cr = Decimal(0)
        tb_bad = False
        for i, r in enumerate(trows, start=2):
            code = (r.get(tcols["account"]) or "").strip()
            if not code:
                continue
            try:
                if "debit" in tcols and "credit" in tcols:
                    dr = money(r.get(tcols["debit"])) or Decimal(0)
                    cr = money(r.get(tcols["credit"])) or Decimal(0)
                else:
                    b = money(r.get(tcols["balance"])) or Decimal(0)
                    dr, cr = (b, Decimal(0)) if b >= 0 else (Decimal(0), -b)
            except ValueError as exc:
                notver.append(f"tb row {i}: account {code} amount {exc.args[0]!r} is unreadable")
                tb_bad = True
                continue
            tb_dr += dr
            tb_cr += cr
            tb[code] = tb.get(code, Decimal(0)) + dr - cr
        if abs(tb_dr - tb_cr) > tol and not tb_bad:
            fails.append(f"trial balance: debits {fmt(tb_dr)} vs credits {fmt(tb_cr)}, off by {fmt(abs(tb_dr - tb_cr))}")
        ledger = {}
        undated = 0
        for i, eid, acct, d, net in lines:
            if not acct or entries[eid]["bad"]:
                continue
            if as_of is not None:
                if d is None:
                    undated += 1
                    continue
                if d > as_of:
                    continue
            ledger[acct] = ledger.get(acct, Decimal(0)) + net
        if undated:
            notver.append(f"tb: {undated} line(s) have no date, so --as-of cannot place them")
        tied = 0
        for acct in sorted(set(tb) | set(ledger)):
            t = tb.get(acct, Decimal(0))
            g = ledger.get(acct, Decimal(0))
            if abs(t - g) <= tol:
                tied += 1
            elif acct not in tb:
                fails.append(f"tb account {acct}: not in the trial balance; ledger net {fmt(g)}")
            elif acct not in ledger:
                fails.append(f"tb account {acct}: trial balance {fmt(t)}, no ledger lines")
            else:
                fails.append(f"tb account {acct}: trial balance {fmt(t)} vs ledger net {fmt(g)}, off by {fmt(abs(t - g))}")
        scope = f" up to {as_of}" if as_of else ""
        print(f"tb: {tied} of {len(set(tb) | set(ledger))} accounts tie to the ledger{scope} "
              f"(net = debits - credits); trial balance debits {fmt(tb_dr)}, credits {fmt(tb_cr)}")

    for s in skipped:
        print(f"SKIPPED {s} (asked with --skip)")
    for w in warns:
        print(f"WARN {w}")
    for f in fails:
        print(f"FAIL {f}")
    for n in notver:
        print(f"NOT VERIFIED {n}")
    print("rule set: double-entry arithmetic only, against your own chart and lock dates; not GAAP or IFRS; "
          "not accounting or audit advice")
    if fails:
        print(f"RESULT fail: {len(fails)} finding(s): " + "; ".join(fails[:3]) + (" ..." if len(fails) > 3 else ""))
        return 1
    if notver:
        print(f"RESULT not verified: {len(notver)} item(s): " + "; ".join(notver[:2]) + (" ..." if len(notver) > 2 else ""))
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
