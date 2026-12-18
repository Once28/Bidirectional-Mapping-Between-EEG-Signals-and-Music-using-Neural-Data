#!/usr/bin/env python3
"""Reconcile captured payments against a processor's settlement report and the bank deposit. Read-only.

  settlement_reconcile.py captures.csv settlement.csv --bank bank.csv
  settlement_reconcile.py captures.csv settlement.csv --deposit 1234.56
  settlement_reconcile.py captures.csv settlement.csv --bank bank.csv --payout po_123 --cutoff 2026-11-30
  settlement_reconcile.py captures.csv settlement.csv --map-settlement payment_id="Charge ID" --out report.json

captures.csv   your own record of captured payments: one row per payment (payment id, amount, currency;
               optional captured date and status; rows whose status is not a captured status are skipped).
settlement.csv the processor's settlement report: one row per charge, refund, chargeback, fee or adjustment,
               with gross, fee and net amounts and, if given, the payout id. Rows of type payout state a
               payout total.
bank.csv       bank statement rows (amount and a reference or description). A deposit is matched to a payout
               when its reference contains the payout id as a whole word.

What it checks:
  match        every capture has a settlement charge with the same payment id, and every settlement charge
               has a capture; ids used twice on either side
  amounts      the capture amount and currency equal the settled gross
  rows         net = gross - fee on every settlement row (fees are treated as a cost whatever their sign)
  refunds      refunds and chargebacks of one payment do not add up to more than it captured
  payout       the net payout recomputed from gross - fee over all rows (charges, refunds, chargebacks,
               reversals, fees, adjustments) equals any payout total the report states, and the bank deposit
Captures dated after --cutoff are listed as in transit, not as unmatched. Refunds of payments not in this
run's captures are listed for information.

Columns are found by common names; --map-captures, --map-settlement and --map-bank CANON=HEADER (repeatable)
name a column the script missed. Row type names come from references/row-types.json; --type NAME=KIND adds one.
Amounts are read as decimals; "(12.50)" and "-12.50" are both negative. --out writes a JSON report to a new
file and refuses to overwrite one.

This is arithmetic on the files you give. It does not know your processor's contract fees or rules, and it is
not accounting advice; a qualified person signs off on the books.

Exit codes: 0 = pass, 1 = fail (unmatched capture or settlement, amount or currency differs, net is not gross
            minus fee, refunds over the captured amount, payout or deposit differs, duplicate id),
            2 = not verified (an unreadable amount, an unknown row type, no deposit to compare, a deposit that
                cannot be told apart) or blocked (a file missing or empty, columns it cannot map).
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
REF = HERE.parent / "references" / "row-types.json"

CAPTURE_ALIASES = {
    "payment_id": ["payment_id", "charge_id", "transaction_id", "txn_id", "id", "payment", "reference"],
    "amount": ["amount", "captured_amount", "capture_amount", "gross", "total"],
    "currency": ["currency", "ccy", "curr"],
    "captured_at": ["captured_at", "captured_on", "capture_date", "created_at", "created", "date"],
    "status": ["status", "state"],
}
SETTLE_ALIASES = {
    "type": ["type", "row_type", "transaction_type", "reporting_category", "category", "kind"],
    "payment_id": ["payment_id", "charge_id", "source_id", "original_payment_id", "transaction_id", "reference", "id"],
    "gross": ["gross", "gross_amount", "amount"],
    "fee": ["fee", "fees", "fee_amount", "processing_fee"],
    "net": ["net", "net_amount"],
    "currency": ["currency", "ccy", "curr"],
    "payout_id": ["payout_id", "payout", "settlement_id", "batch_id", "transfer_id"],
}
BANK_ALIASES = {
    "amount": ["amount", "credit", "deposit", "value", "paid_in"],
    "reference": ["reference", "description", "memo", "narrative", "details", "text"],
    "date": ["date", "value_date", "booking_date", "posted"],
}
DEBIT_KINDS = ("refund", "chargeback")
NO_PAYOUT = "(no payout id)"


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def money(text):
    """Parse an amount; None if empty, ValueError if unreadable."""
    if text is None or str(text).strip() == "":
        return None
    s = re.sub(r"^[^\d\-\(\.]+", "", str(text).strip()).replace(",", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    return -value if neg else value


def fmt(d):
    return f"{d:,.2f}" if isinstance(d, Decimal) else str(d)


def map_headers(headers, mapping, aliases):
    found, normed = {}, {norm(h): h for h in headers}
    for canon, actual in mapping.items():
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


def read_table(path, mapping, aliases):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = map_headers(headers, mapping, aliases)
    out = []
    for i, row in enumerate(rows, 2):
        rec = {c: (row.get(cols[c]) or "").strip() if c in cols else "" for c in aliases}
        if any(v.strip() for v in row.values() if isinstance(v, str)):
            rec["_row"] = i
            out.append(rec)
    return out, headers, cols


def parse_maps(items, aliases, flag):
    mapping = {}
    for m in items:
        if "=" not in m:
            raise SystemExit(f"blocked: {flag} {m!r} is not CANON=HEADER")
        k, v = m.split("=", 1)
        if k.strip() not in aliases:
            raise SystemExit(f"blocked: {flag} {k.strip()!r} is not a canonical name; use one of: {', '.join(aliases)}")
        mapping[k.strip()] = v.strip()
    return mapping


def load_ref():
    data = json.loads(REF.read_text(encoding="utf-8"))
    kinds = {}
    for kind, entry in data["kinds"].items():
        for name in entry["value"]:
            kinds[norm(name)] = kind
    statuses = {norm(s) for s in data["capture_statuses"]["value"]}
    return kinds, statuses, Decimal(data["tolerance"]["value"])


def parse_date(text):
    try:
        return datetime.date.fromisoformat(str(text).strip()[:10])
    except ValueError:
        return None


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("captures", help="CSV of captured payments from your own system")
    p.add_argument("settlement", help="CSV settlement report from the payment processor")
    p.add_argument("--bank", help="CSV bank statement; deposits matched to payouts by the payout id in the reference")
    p.add_argument("--deposit", help="the bank deposit amount, when there is one payout and no bank file")
    p.add_argument("--payout", help="compare only this payout id with the bank (matching still uses every row)")
    p.add_argument("--cutoff", help="YYYY-MM-DD; captures after this date are in transit, not unmatched")
    p.add_argument("--tolerance", help="allowed difference per comparison (default from references/row-types.json)")
    p.add_argument("--type", action="append", default=[], metavar="NAME=KIND", help="add a row type name (repeatable)")
    p.add_argument("--map-captures", action="append", default=[], metavar="CANON=HEADER")
    p.add_argument("--map-settlement", action="append", default=[], metavar="CANON=HEADER")
    p.add_argument("--map-bank", action="append", default=[], metavar="CANON=HEADER")
    p.add_argument("--out", help="write a JSON report to this NEW file (refuses to overwrite)")
    args = p.parse_args()

    kinds, statuses, tolerance = load_ref()
    print(f"note: row type names and the default tolerance come from {REF.name} (example set, verified false)")
    for t in args.type:
        if "=" not in t:
            print(f"blocked: --type {t!r} is not NAME=KIND")
            return 2
        name, kind = t.split("=", 1)
        if kind.strip() not in {"charge", "refund", "chargeback", "chargeback_reversal", "fee", "adjustment", "payout"}:
            print(f"blocked: --type kind {kind.strip()!r} is not one of charge refund chargeback chargeback_reversal fee adjustment payout")
            return 2
        kinds[norm(name)] = kind.strip()
    try:
        if args.tolerance is not None:
            tolerance = abs(Decimal(args.tolerance))
        deposit_arg = money(args.deposit) if args.deposit is not None else None
    except (InvalidOperation, ValueError):
        print("blocked: --tolerance or --deposit is not a number")
        return 2
    cutoff = None
    if args.cutoff:
        cutoff = parse_date(args.cutoff)
        if cutoff is None:
            print(f"blocked: --cutoff {args.cutoff!r} is not YYYY-MM-DD")
            return 2
    if args.out and pathlib.Path(args.out).exists():
        print(f"blocked: {args.out} already exists; give a new file name for --out")
        return 2
    if args.bank and deposit_arg is not None:
        print("blocked: give --bank or --deposit, not both")
        return 2
    try:
        mc = parse_maps(args.map_captures, CAPTURE_ALIASES, "--map-captures")
        ms = parse_maps(args.map_settlement, SETTLE_ALIASES, "--map-settlement")
        mb = parse_maps(args.map_bank, BANK_ALIASES, "--map-bank")
    except SystemExit as exc:
        print(exc)
        return 2

    for f in [args.captures, args.settlement] + ([args.bank] if args.bank else []):
        if not pathlib.Path(f).is_file():
            print(f"blocked: {f} does not exist or is not a file")
            return 2
    caps, cap_heads, cap_cols = read_table(args.captures, mc, CAPTURE_ALIASES)
    sets, set_heads, set_cols = read_table(args.settlement, ms, SETTLE_ALIASES)
    for label, rows, heads, cols, need, flag in (
            ("captures", caps, cap_heads, cap_cols, ("payment_id", "amount"), "--map-captures"),
            ("settlement", sets, set_heads, set_cols, ("payment_id",), "--map-settlement")):
        if not rows:
            print(f"blocked: no rows in the {label} file")
            return 2
        missing = [c for c in need if c not in cols]
        if missing:
            print(f"columns seen in {label}: {', '.join(heads)}")
            print(f"blocked: no {' or '.join(missing)} column in {label}; name it with {flag} {missing[0]}=<header>")
            return 2
    if not any(c in set_cols for c in ("gross", "net")):
        print(f"columns seen in settlement: {', '.join(set_heads)}")
        print("blocked: no gross or net amount column in settlement; name it with --map-settlement gross=<header>")
        return 2

    fails, nv, warns, info = [], [], [], []
    print(f"checked: {len(caps)} capture rows in {pathlib.Path(args.captures).name}, "
          f"{len(sets)} settlement rows in {pathlib.Path(args.settlement).name}, tolerance {tolerance}")

    # captures
    captured, transit, skipped = {}, [], 0
    for r in caps:
        if "status" in cap_cols and r["status"] and norm(r["status"]) not in statuses:
            skipped += 1
            continue
        pid = r["payment_id"]
        if not pid:
            nv.append(f"captures row {r['_row']}: no payment id")
            continue
        try:
            amt = money(r["amount"])
        except ValueError:
            nv.append(f"captures row {r['_row']} ({pid}): unreadable amount {r['amount']!r}")
            continue
        if amt is None:
            nv.append(f"captures row {r['_row']} ({pid}): no amount")
            continue
        when = parse_date(r["captured_at"]) if r["captured_at"] else None
        if cutoff and when and when > cutoff:
            transit.append(f"{pid} {fmt(amt)} captured {when}")
            continue
        if pid in captured:
            fails.append(f"payment id {pid} is captured twice (rows {captured[pid]['row']} and {r['_row']})")
            continue
        captured[pid] = {"amount": amt, "currency": r["currency"].upper(), "row": r["_row"]}
    if skipped:
        info.append(f"{skipped} capture rows skipped: status is not a captured status")

    # settlement rows
    charges, debits, payouts, stated = {}, {}, {}, {}
    fee_total, unknown_rows, currencies, unsure = Decimal(0), 0, set(), set()
    for r in sets:
        row = r["_row"]
        if "type" in set_cols:
            kind = kinds.get(norm(r["type"]))
        else:
            kind = None
        try:
            gross, fee, net = money(r["gross"]), money(r["fee"]), money(r["net"])
        except ValueError as exc:
            nv.append(f"settlement row {row}: unreadable amount {exc.args[0]!r}")
            unknown_rows += 1
            unsure.add(r["payment_id"])
            continue
        if "type" not in set_cols:
            kind = "refund" if (gross if gross is not None else net or 0) < 0 else "charge"
        if kind is None:
            nv.append(f"settlement row {row}: unknown type {r['type']!r}; add it with --type {r['type']}=<kind>")
            unknown_rows += 1
            unsure.add(r["payment_id"])
            continue
        po = r["payout_id"] or NO_PAYOUT
        if r["currency"]:
            currencies.add(r["currency"].upper())
        if kind == "payout":
            val = net if net is not None else gross
            if val is not None:
                stated[po] = abs(val)
            continue
        fee_c = abs(fee) if fee is not None else Decimal(0)
        if kind in DEBIT_KINDS + ("fee",):
            gross = -abs(gross) if gross is not None else None
            net = -abs(net) if net is not None else None
        if kind == "fee" and gross is None and net is None:
            gross = Decimal(0)
        if gross is None:
            if net is None:
                nv.append(f"settlement row {row}: no gross or net amount")
                unknown_rows += 1
                continue
            if kind in ("charge",) + DEBIT_KINDS:
                nv.append(f"settlement row {row}: no gross amount, net {fmt(net)} used as given")
            contrib = net
        else:
            contrib = gross - fee_c
            if net is not None and abs(net - contrib) > tolerance:
                fails.append(f"settlement row {row} ({r['payment_id'] or kind}): net {fmt(net)} is not gross {fmt(gross)} "
                             f"minus fee {fmt(fee_c)} = {fmt(contrib)} (off by {fmt(net - contrib)})")
        fee_total += fee_c + (abs(gross) if kind == "fee" and gross else 0)
        payouts[po] = payouts.get(po, Decimal(0)) + contrib
        pid = r["payment_id"]
        if kind == "charge":
            if not pid:
                nv.append(f"settlement row {row}: charge with no payment id")
            elif pid in charges:
                fails.append(f"payment id {pid} is settled twice (rows {charges[pid]['row']} and {row})")
            else:
                charges[pid] = {"gross": gross, "currency": r["currency"].upper(), "row": row, "payout": po}
        elif kind in DEBIT_KINDS and pid:
            debits.setdefault(pid, []).append((kind, abs(gross if gross is not None else net), row))

    # matching
    for pid, c in captured.items():
        s = charges.get(pid)
        if s is None and pid in unsure:
            continue
        if s is None:
            fails.append(f"captured but not settled: {pid} {fmt(c['amount'])} {c['currency']} (captures row {c['row']})")
            continue
        if s["gross"] is not None and abs(s["gross"] - c["amount"]) > tolerance:
            fails.append(f"amount differs for {pid}: captured {fmt(c['amount'])}, settled gross {fmt(s['gross'])}")
        if c["currency"] and s["currency"] and c["currency"] != s["currency"]:
            fails.append(f"currency differs for {pid}: captured {c['currency']}, settled {s['currency']}")
    for pid, s in charges.items():
        if pid not in captured:
            fails.append(f"settled but no capture: {pid} gross {fmt(s['gross'])} (settlement row {s['row']})")
    for pid, items in debits.items():
        total = sum(a for _, a, _ in items)
        base = captured.get(pid, {}).get("amount") or (charges.get(pid) or {}).get("gross")
        what = " and ".join(sorted({k for k, _, _ in items}))
        if base is None:
            info.append(f"{what} of {fmt(total)} for {pid}, a payment not in this run (an earlier capture)")
        elif total > base + tolerance:
            fails.append(f"{what} for {pid} total {fmt(total)}, more than the {fmt(base)} captured")

    # payouts and deposit; when rows were left out a payout difference is not verified, not a failure
    payout_issue = nv.append if unknown_rows else fails.append
    for po in sorted(stated):
        calc = payouts.get(po, Decimal(0))
        if abs(stated[po] - calc) > tolerance:
            payout_issue(f"payout {po}: report states {fmt(stated[po])}, rows add up to {fmt(calc)}")
    targets = [args.payout] if args.payout else sorted(payouts)
    if args.payout and args.payout not in payouts:
        print(f"blocked: payout {args.payout} is not in the settlement report; payouts seen: {', '.join(sorted(payouts))}")
        return 2
    for po in targets:
        print(f"payout {po}: recomputed net {fmt(payouts[po])}" + (f", report states {fmt(stated[po])}" if po in stated else ""))
    print(f"fees in this report: {fmt(fee_total)}")
    if unknown_rows:
        nv.append(f"{unknown_rows} settlement rows left out of the payout, so the recomputed payout is incomplete")
    if len(currencies) > 1:
        nv.append(f"more than one currency in the settlement ({', '.join(sorted(currencies))}); payouts are not compared "
                  "with the bank across currencies")
    elif deposit_arg is not None:
        if len(targets) > 1:
            print(f"blocked: {len(targets)} payouts in the report; give --payout <id> with --deposit, or use --bank")
            return 2
        diff = deposit_arg - payouts[targets[0]]
        print(f"deposit given: {fmt(deposit_arg)}")
        if abs(diff) > tolerance:
            payout_issue(f"deposit {fmt(deposit_arg)} differs from recomputed payout {targets[0]} {fmt(payouts[targets[0]])} "
                         f"by {fmt(diff)} ({'short' if diff < 0 else 'over'})")
    elif args.bank:
        bank, bank_heads, bank_cols = read_table(args.bank, mb, BANK_ALIASES)
        if not bank or "amount" not in bank_cols:
            print(f"columns seen in bank: {', '.join(bank_heads)}")
            print("blocked: no rows or no amount column in the bank file; name it with --map-bank amount=<header>")
            return 2
        print(f"checked: {len(bank)} bank rows in {pathlib.Path(args.bank).name}")
        for po in targets:
            if po == NO_PAYOUT:
                credits = []
                for b in bank:
                    try:
                        if (money(b["amount"]) or 0) > 0:
                            credits.append(b)
                    except ValueError:
                        pass
                hits = credits if len(credits) == 1 else []
                if len(credits) != 1:
                    nv.append(f"the report has no payout id and the bank has {len(credits)} credits; "
                              "cannot tell which is the payout; use --deposit")
                    continue
            else:
                # whole-id match, so po_1 does not pick up a reference that names po_12
                pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(po) + r"(?![A-Za-z0-9])", re.IGNORECASE)
                hits = [b for b in bank if pat.search(b["reference"])]
            if not hits:
                fails.append(f"no bank deposit found for payout {po} (recomputed {fmt(payouts[po])})")
                continue
            if len(hits) > 1:
                nv.append(f"payout {po}: {len(hits)} bank rows mention it (rows {', '.join(str(h['_row']) for h in hits)})")
                continue
            try:
                got = money(hits[0]["amount"])
            except ValueError:
                nv.append(f"bank row {hits[0]['_row']}: unreadable amount {hits[0]['amount']!r}")
                continue
            diff = got - payouts[po]
            print(f"payout {po}: bank row {hits[0]['_row']} deposit {fmt(got)}")
            if abs(diff) > tolerance:
                payout_issue(f"deposit for payout {po} is {fmt(got)}, recomputed payout is {fmt(payouts[po])}: "
                             f"{fmt(abs(diff))} {'short' if diff < 0 else 'over'}")
    else:
        nv.append("no bank deposit given (--bank or --deposit); the payout was recomputed but not compared with the bank")

    for t in transit:
        print(f"IN TRANSIT {t} (after cutoff {cutoff})")
    for i in info:
        print(f"INFO {i}")
    for w in warns:
        print(f"WARN {w}")
    for f in fails:
        print(f"FAIL {f}")
    for n in nv:
        print(f"NOT VERIFIED {n}")
    print(f"summary: {len(captured)} captures, {len(charges)} settled charges, {len(fails)} failures, {len(nv)} not verified")
    if args.out:
        report = {"fail": fails, "not_verified": nv, "info": info, "in_transit": transit,
                  "payouts": {k: str(v) for k, v in payouts.items()}, "fees": str(fee_total)}
        with open(args.out, "x", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print(f"report written to {args.out}")
    if fails:
        print(f"RESULT fail: {len(fails)} problems, first: {fails[0]}")
        return 1
    if nv:
        print(f"RESULT not verified: {nv[0]}" + (f" (+{len(nv) - 1} more)" if len(nv) > 1 else ""))
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
