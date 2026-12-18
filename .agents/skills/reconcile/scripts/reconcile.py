#!/usr/bin/env python3
"""Reconcile a bank statement against the books (cash account) line by line. Read-only.

  reconcile.py bank.csv books.csv
  reconcile.py bank.csv books.csv --bank-balance 4737.40 --books-balance 4910.00
  reconcile.py bank.csv books.csv --window 5 --max-group 3 --out rec.csv
  reconcile.py bank.csv books.csv --bank-map amount="Amount (USD)" --books-map reference="Doc no"

How lines are matched, in this order (each line is used once):
  1 reference   the same reference on both sides (or the books reference found inside the bank
                reference or description), the same amount, dates within --window days.
                Same reference but a different amount: listed as AMOUNT DIFFERS (a fail).
                Same reference and amount but dates further apart: a note, left unmatched.
  2 amount      the same amount, dates within --window days, the nearest date wins. Two equally near
                candidates that differ: AMBIGUOUS (not verified), left unmatched.
  3 many-to-one one line on one side equal to the sum of 2 to --max-group lines of the same sign on the
                other side, all within --window days (a deposit batch, a split card settlement).
                More than one way to make the sum: AMBIGUOUS.

Amounts are signed from the account holder's view on both sides: money in is +, money out is -.
Columns found by common names: date, amount, reference, description, currency. Instead of one amount
column a file may have money in / money out columns. Debit and credit columns mean: on the bank
statement credit = money in; in the books debit = money in. --negate-books flips the books sign.
Dates are YYYY-MM-DD unless --date-format (strptime) is given. Amounts are read as Decimal.

The reconciled difference:
  with --bank-balance and --books-balance (closing balances; the opening balances are taken as agreed)
      adjusted bank  = bank balance  + unmatched books items (deposits in transit, outstanding payments)
      adjusted books = books balance + unmatched bank items  (fees, interest, items not yet recorded)
      unexplained    = adjusted bank - adjusted books; it has to be 0.00 to pass
  without balances the two files have to match completely: any unmatched line is a fail.

Exit codes: 0 = pass, 1 = fail (unexplained difference, unmatched lines without balances, amount differs
on a shared reference), 2 = not verified (ambiguous matches, unreadable rows) or blocked (missing file,
no rows, a date or amount column it cannot find, mixed currencies, only one balance given).
The last line printed is the result. --out writes a new CSV of every line and its status; it refuses to
overwrite. Defaults are in references/defaults.json. Not accounting or audit advice.
"""
import argparse
import csv
import datetime
import itertools
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
DEFAULTS_FILE = HERE.parent / "references" / "defaults.json"

ALIASES = {
    "date": ["date", "transaction_date", "txn_date", "posting_date", "posted", "value_date", "entry_date",
             "booking_date"],
    "amount": ["amount", "amt", "value", "net_amount", "signed_amount"],
    "money_in": ["money_in", "paid_in", "deposit", "deposits", "receipts", "in", "inflow"],
    "money_out": ["money_out", "paid_out", "withdrawal", "withdrawals", "payments", "out", "outflow"],
    "debit": ["debit", "dr", "debit_amount"],
    "credit": ["credit", "cr", "credit_amount"],
    "reference": ["reference", "ref", "ref_no", "doc_no", "document", "cheque_no", "check_no", "transaction_id",
                  "txn_id", "id"],
    "description": ["description", "details", "narrative", "memo", "particulars", "payee", "text"],
    "currency": ["currency", "ccy", "curr"],
}
CANON = list(ALIASES)


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def refkey(text):
    return re.sub(r"[^A-Z0-9]+", "", str(text or "").upper())


def money(text):
    """Decimal from an amount string; None if empty; ValueError if unreadable."""
    if text is None:
        return None
    s = str(text).strip()
    if s == "":
        return None
    s = re.sub(r"^[^\d\-\(\.+]+", "", s).replace(",", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    if s.endswith("-"):
        neg, s = True, s[:-1]
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    return -value if neg else value


def load_defaults():
    try:
        data = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))
        return {k: v["value"] for k, v in data.items() if isinstance(v, dict) and "value" in v}
    except (OSError, ValueError):
        return {}


class Line:
    def __init__(self, side, row, date, amount, ref, desc):
        self.side, self.row, self.date, self.amount = side, row, date, amount
        self.ref, self.desc = ref, desc
        self.status, self.match, self.note = "unmatched", "", ""

    def label(self):
        bits = [self.date.isoformat(), f"{self.amount:,.2f}"]
        if self.ref:
            bits.append(self.ref)
        elif self.desc:
            bits.append(self.desc[:30])
        return f"{self.side} row {self.row} (" + ", ".join(bits) + ")"


def parse_map(items, side):
    out = {}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"blocked: --{side}-map needs canonical=header, got {item!r}")
        k, v = item.split("=", 1)
        k = norm(k)
        if k not in CANON:
            raise SystemExit(f"blocked: --{side}-map {k!r} is not a canonical name ({' '.join(CANON)})")
        out[k] = v.strip()
    return out


def map_headers(headers, mapping):
    found, normed = {}, {norm(h): h for h in headers}
    for canon, actual in mapping.items():
        if actual in headers:
            found[canon] = actual
        elif norm(actual) in normed:
            found[canon] = normed[norm(actual)]
    for canon, names in ALIASES.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    return found


def parse_date(text, fmt):
    s = (text or "").strip()
    if not s:
        raise ValueError("empty date")
    if fmt:
        return datetime.datetime.strptime(s, fmt).date()
    return datetime.date.fromisoformat(s[:10])


def read_side(path, side, mapping, fmt, negate, problems, currencies):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    if not rows:
        raise SystemExit(f"blocked: {side} file {path.name} has no rows")
    cols = map_headers(headers, mapping)
    has_amount = "amount" in cols or ("money_in" in cols and "money_out" in cols) or \
        ("debit" in cols and "credit" in cols)
    if "date" not in cols or not has_amount:
        missing = [c for c in ("date",) if c not in cols] + ([] if has_amount else ["amount"])
        print(f"{side}: columns seen: {', '.join(headers)}")
        raise SystemExit(f"blocked: {side} file has no {' or '.join(missing)} column; name it with "
                         f"--{side}-map {missing[0]}=\"<header>\"")
    lines = []
    for i, row in enumerate(rows, 2):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else ""
        if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
            continue
        try:
            date = parse_date(get("date"), fmt)
        except ValueError:
            problems.append(f"{side} row {i}: unreadable date {get('date')!r}")
            continue
        try:
            if "amount" in cols:
                amount = money(get("amount"))
            elif "money_in" in cols and "money_out" in cols:
                a, b = money(get("money_in")), money(get("money_out"))
                amount = None if a is None and b is None else (a or 0) - abs(b or 0)
            else:
                d, c = money(get("debit")), money(get("credit"))
                if d is None and c is None:
                    amount = None
                elif side == "bank":
                    amount = (c or 0) - abs(d or 0)
                else:
                    amount = (d or 0) - abs(c or 0)
        except ValueError as exc:
            problems.append(f"{side} row {i}: unreadable amount {exc.args[0]!r}")
            continue
        if amount is None:
            problems.append(f"{side} row {i}: no amount")
            continue
        if negate:
            amount = -amount
        if "currency" in cols and get("currency"):
            currencies.add(get("currency").upper())
        lines.append(Line(side, i, date, amount, get("reference"), get("description")))
    return lines


def ref_hit(bank, book):
    """True when both lines carry the same reference. The books reference may also appear inside the bank
    reference or description, but only as a whole token: INV-1 is found in "paid INV-1 thanks", not in INV-12."""
    bk = refkey(book.ref)
    if not bk:
        return False
    if refkey(bank.ref) == bk:
        return True
    if len(bk) < 4:
        return False
    parts = re.findall(r"[A-Z0-9]+", str(book.ref).upper())
    pattern = r"(?<![A-Z0-9])" + r"[^A-Z0-9]*".join(map(re.escape, parts)) + r"(?![A-Z0-9])"
    return any(re.search(pattern, str(t or "").upper()) for t in (bank.ref, bank.desc))


def pair(a, b, how, n):
    a.status = b.status = "matched"
    a.match, b.match = f"M{n} {how} {b.side} row {b.row}", f"M{n} {how} {a.side} row {a.row}"
    print(f"MATCH M{n} {how}: {a.label()} = {b.label()}")


def main():
    d = load_defaults()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bank", type=pathlib.Path, help="bank statement CSV")
    ap.add_argument("books", type=pathlib.Path, help="books / cash ledger CSV")
    ap.add_argument("--bank-balance", help="closing balance on the bank statement")
    ap.add_argument("--books-balance", help="closing balance of the cash account in the books")
    ap.add_argument("--window", type=int, default=int(d.get("window_days", 3)), help="days apart a match may be")
    ap.add_argument("--max-group", type=int, default=int(d.get("max_group", 4)), help="most lines in a many-to-one")
    ap.add_argument("--max-candidates", type=int, default=int(d.get("max_candidates", 14)),
                    help="most candidate lines searched for one many-to-one")
    ap.add_argument("--stale-days", type=int, default=int(d.get("stale_days", 30)),
                    help="warn on unmatched lines older than this before the last date")
    ap.add_argument("--date-format", help="strptime format when dates are not YYYY-MM-DD")
    ap.add_argument("--negate-books", action="store_true", help="flip the sign of every books amount")
    ap.add_argument("--bank-map", action="append", help="canonical=header for the bank file (repeatable)")
    ap.add_argument("--books-map", action="append", help="canonical=header for the books file (repeatable)")
    ap.add_argument("--out", type=pathlib.Path, help="write a NEW CSV of every line and its status")
    args = ap.parse_args()

    for p in (args.bank, args.books):
        if not p.is_file():
            print(f"blocked: {p} does not exist or is not a file")
            return 2
    if (args.bank_balance is None) != (args.books_balance is None):
        print("blocked: give both --bank-balance and --books-balance, or neither")
        return 2
    if args.out and args.out.exists():
        print(f"blocked: {args.out} exists; --out refuses to overwrite, pick a new name")
        return 2
    try:
        balances = None
        if args.bank_balance is not None:
            balances = (money(args.bank_balance), money(args.books_balance))
            if None in balances:
                raise ValueError("empty")
    except ValueError:
        print("blocked: a balance is not a readable amount")
        return 2
    try:
        bank_map, books_map = parse_map(args.bank_map, "bank"), parse_map(args.books_map, "books")
        problems, currencies = [], set()
        bank = read_side(args.bank, "bank", bank_map, args.date_format, False, problems, currencies)
        books = read_side(args.books, "books", books_map, args.date_format, args.negate_books, problems,
                          currencies)
    except SystemExit as exc:
        print(exc.code)
        return 2
    if len(currencies) > 1:
        print(f"blocked: more than one currency ({', '.join(sorted(currencies))}); convert first (fx-check)")
        return 2
    if not bank or not books:
        print("\n".join(f"NOT VERIFIED {p}" for p in problems))
        print("blocked: no readable lines on the " + ("bank" if not bank else "books") + " side")
        return 2

    win = datetime.timedelta(days=args.window)
    fails, notes, ambiguous, warns = [], [], [], []
    n = 0
    print(f"checked: {len(bank)} bank lines from {args.bank.name}, {len(books)} books lines from {args.books.name}")
    print(f"rules: window {args.window} days, many-to-one up to {args.max_group} lines, amounts as Decimal")

    # 1 reference: first the exact pairs (same reference, amount and window), so a looser reference hit on
    # another line cannot take a books line that has its own exact partner
    for b in bank:
        exact = [k for k in books if k.status == "unmatched" and refkey(k.ref) and refkey(k.ref) == refkey(b.ref)
                 and k.amount == b.amount and abs(k.date - b.date) <= win]
        if exact:
            exact.sort(key=lambda k: abs(k.date - b.date))
            n += 1
            pair(b, exact[0], "reference", n)
    for b in bank:
        if b.status != "unmatched":
            continue
        same = [k for k in books if k.status == "unmatched" and ref_hit(b, k)]
        if not same:
            continue
        exact = [k for k in same if k.amount == b.amount and abs(k.date - b.date) <= win]
        if exact:
            exact.sort(key=lambda k: abs(k.date - b.date))
            n += 1
            pair(b, exact[0], "reference", n)
            continue
        far = [k for k in same if k.amount == b.amount]
        if far:
            k = min(far, key=lambda k: abs(k.date - b.date))
            notes.append(f"{b.label()} and {k.label()} share reference and amount but are "
                         f"{abs(k.date - b.date).days} days apart (window {args.window}); left unmatched")
            continue
        k = min(same, key=lambda k: abs(k.date - b.date))
        b.status = k.status = "amount differs"
        b.match, k.match = f"same reference as books row {k.row}", f"same reference as bank row {b.row}"
        fails.append(f"AMOUNT DIFFERS reference {k.ref or b.ref}: bank {b.amount:,.2f} on {b.date}, books "
                     f"{k.amount:,.2f} on {k.date}, difference {b.amount - k.amount:,.2f}")

    # 2 amount and date
    for b in sorted(bank, key=lambda x: (x.date, x.row)):
        if b.status != "unmatched":
            continue
        cands = [k for k in books if k.status == "unmatched" and k.amount == b.amount and abs(k.date - b.date) <= win]
        if not cands:
            continue
        best = min(abs(k.date - b.date) for k in cands)
        top = [k for k in cands if abs(k.date - b.date) == best]
        if len({(k.date, refkey(k.ref), refkey(k.desc)) for k in top}) > 1:
            b.status = "ambiguous"
            b.note = "could match books rows " + ", ".join(str(k.row) for k in top)
            ambiguous.append(f"AMBIGUOUS {b.label()} could match {len(top)} books lines: "
                             + "; ".join(k.label() for k in top))
            continue
        n += 1
        pair(b, top[0], "amount", n)

    # 3 many-to-one, both directions
    for one_side, many_side in ((bank, books), (books, bank)):
        for one in sorted(one_side, key=lambda x: (x.date, x.row)):
            if one.status != "unmatched" or one.amount == 0:
                continue
            cands = [m for m in many_side if m.status == "unmatched" and abs(m.date - one.date) <= win
                     and (m.amount > 0) == (one.amount > 0) and abs(m.amount) < abs(one.amount)]
            if len(cands) < 2:
                continue
            if len(cands) > args.max_candidates:
                ambiguous.append(f"NOT SEARCHED {one.label()}: {len(cands)} candidate lines, more than "
                                 f"--max-candidates {args.max_candidates}")
                continue
            hits = []
            for size in range(2, min(args.max_group, len(cands)) + 1):
                for combo in itertools.combinations(cands, size):
                    if sum(m.amount for m in combo) == one.amount:
                        hits.append(combo)
                        if len(hits) > 1:
                            break
                if len(hits) > 1:
                    break
            if len(hits) == 1:
                n += 1
                for m in hits[0]:
                    m.status = "matched"
                    m.match = f"M{n} many-to-one {one.side} row {one.row}"
                one.status = "matched"
                one.match = f"M{n} many-to-one {many_side[0].side} rows " + "+".join(str(m.row) for m in hits[0])
                print(f"MANY-TO-ONE {one.label()} = " + " + ".join(m.label() for m in hits[0]))
            elif len(hits) > 1:
                one.status = "ambiguous"
                ambiguous.append(f"AMBIGUOUS {one.label()}: more than one set of {many_side[0].side} lines sums to it")

    matched = sum(1 for x in bank + books if x.status == "matched")
    print(f"matched: {n} matches covering {matched} of {len(bank) + len(books)} lines")
    for note in notes:
        print(f"NOTE {note}")

    un_bank = [x for x in bank if x.status != "matched"]
    un_books = [x for x in books if x.status != "matched"]
    last = max(x.date for x in bank + books)
    stale = datetime.timedelta(days=args.stale_days)
    for x in un_bank:
        print(f"UNMATCHED in bank, not in books: {x.label()}" + (f" [{x.status}]" if x.status != "unmatched" else ""))
    for x in un_books:
        print(f"UNMATCHED in books, not in bank: {x.label()}" + (f" [{x.status}]" if x.status != "unmatched" else ""))
    for x in un_bank + un_books:
        if last - x.date > stale:
            warns.append(f"{x.label()} is unmatched and {(last - x.date).days} days older than the last date "
                         f"{last} (over {args.stale_days})")
    seen = {}
    for x in bank + books:
        key = (x.side, x.date, x.amount, refkey(x.ref))
        if refkey(x.ref) and key in seen:
            warns.append(f"possible duplicate: {x.label()} repeats {x.side} row {seen[key]}")
        seen.setdefault(key, x.row)

    ub = sum((x.amount for x in un_bank), Decimal("0"))
    uk = sum((x.amount for x in un_books), Decimal("0"))
    if balances:
        bb, kb = balances
        adj_bank, adj_books = bb + uk, kb + ub
        gap = adj_bank - adj_books
        print(f"difference: bank balance {bb:,.2f} - books balance {kb:,.2f} = {bb - kb:,.2f}")
        print(f"explained: adjusted bank {bb:,.2f} + unmatched books {uk:,.2f} = {adj_bank:,.2f}; "
              f"adjusted books {kb:,.2f} + unmatched bank {ub:,.2f} = {adj_books:,.2f}")
        if gap == 0:
            print("unexplained difference: 0.00")
        else:
            fails.append(f"UNEXPLAINED DIFFERENCE {gap:,.2f} after all unmatched items (adjusted bank "
                         f"{adj_bank:,.2f}, adjusted books {adj_books:,.2f})")
    else:
        print(f"difference: bank lines total {sum((x.amount for x in bank), Decimal('0')):,.2f}, books lines "
              f"total {sum((x.amount for x in books), Decimal('0')):,.2f}; no closing balances given, so every "
              "line has to match")
        if un_bank or un_books:
            fails.append(f"UNMATCHED LINES {len(un_bank)} in bank only (total {ub:,.2f}), {len(un_books)} in books "
                         f"only (total {uk:,.2f}); give both closing balances to treat them as reconciling items")

    for w in warns:
        print(f"WARN {w}")
    for a in ambiguous:
        print(a)
    for p in problems:
        print(f"NOT VERIFIED {p}")
    for f in fails:
        print(f"FAIL {f}")

    if args.out:
        with open(args.out, "x", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["side", "row", "date", "amount", "reference", "description", "status", "match", "note"])
            for x in bank + books:
                w.writerow([x.side, x.row, x.date.isoformat(), str(x.amount), x.ref, x.desc, x.status, x.match, x.note])
        print(f"wrote {args.out}")

    print("Not accounting or audit advice; a qualified person signs off the reconciliation.")
    if fails:
        tags = []
        for f in fails:
            tag = re.match(r"[A-Z ]+[A-Z]", f).group(0).lower()
            if tag not in tags:
                tags.append(tag)
        print(f"RESULT fail: {len(fails)} problem(s): {', '.join(tags)}")
        return 1
    if ambiguous or problems:
        print(f"RESULT not verified: {len(ambiguous)} ambiguous or unsearched match(es), {len(problems)} unreadable row(s)")
        return 2
    extra = f", {len(un_bank) + len(un_books)} reconciling item(s) explain the difference" if balances else ""
    print(f"RESULT pass: every line matched or explained{extra}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
