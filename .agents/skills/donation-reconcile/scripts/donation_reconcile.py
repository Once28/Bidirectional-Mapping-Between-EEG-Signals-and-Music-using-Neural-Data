#!/usr/bin/env python3
"""Reconcile donations across the donor database, the payment processor export and the bank. Read-only.

  donation_reconcile.py --donors gifts.csv --processor stripe.csv --bank bank.csv
  donation_reconcile.py --donors gifts.csv --processor stripe.csv --bank bank.csv --threshold 250
  donation_reconcile.py --donors gifts.csv --bank bank.csv          cheque and cash gifts only
  donation_reconcile.py ... --map donors.amount="Gift Amt" --map bank.reference="Narrative"

What it checks:
  gifts      every gift id is unique and its amount readable; void or cancelled gifts are skipped
  processor  every processor charge has a gift in the donor database with the same amount (by the
             transaction id the gift records), and every online gift has its charge in the export
  fees       gross - fee = net on every processor row; every fee is listed, with the total
  refunds    every processor refund points at a gift marked refunded in the donor database, and every
             gift marked refunded has a refund in the processor export
  payouts    the net of all processor rows in a payout = the bank deposit whose reference names the payout
  offline    cheque and cash gifts grouped by their deposit reference = the bank deposit with that reference
  bank       every bank credit is explained by a payout or an offline deposit
  receipts   every gift at or above the threshold that is not refunded has a receipt id; no receipt id repeats
Processor rows with no payout id are listed as in transit (a reconciling item); they do not fail the check.

The receipt threshold comes from references/receipt-threshold.json (an example rule from US IRS
Publication 1771, Rev. 3-2016, not verified) unless --threshold is given. Set it to the rule that applies to you. This is
arithmetic and matching on your own exports; it is not accounting, tax or legal advice.

Files are CSV with a header row. Columns are found by common names; --map file.canon=header names one the
script missed (file is donors, processor or bank). Canonical names:
  donors:    gift_id date donor amount method processor_ref deposit_ref receipt status currency
  processor: txn_id date type gross fee net payout_id original_txn currency
  bank:      date amount reference currency
A gift is online when it has a processor_ref (or a card or online method), offline when it has a deposit_ref
(or a cheque, check, cash or transfer method).

Exit codes: 0 = pass, 1 = fail (an unmatched gift, charge, refund or deposit, an amount or fee that does not
            add up, a missing or repeated receipt, a repeated gift or transaction id),
            2 = not verified (a file not given, an unreadable amount, mixed currencies, no receipt column)
                or blocked (a file missing, a column it cannot map). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
THRESHOLD_FILE = HERE.parent / "references" / "receipt-threshold.json"

ALIASES = {
    "donors": {
        "gift_id": ["gift_id", "gift", "donation_id", "gift_no", "gift_number", "id"],
        "date": ["date", "gift_date", "donation_date", "received", "received_on"],
        "donor": ["donor", "donor_id", "constituent", "constituent_id", "name"],
        "amount": ["amount", "gift_amount", "donation_amount", "gross", "total"],
        "method": ["method", "payment_method", "payment_type", "channel", "type"],
        "processor_ref": ["processor_ref", "transaction_id", "txn_id", "charge_id", "payment_id", "processor_id"],
        "deposit_ref": ["deposit_ref", "deposit_id", "deposit", "bank_ref", "batch", "batch_id"],
        "receipt": ["receipt", "receipt_id", "receipt_no", "receipt_number", "acknowledgment", "acknowledgement"],
        "status": ["status", "gift_status"],
        "currency": ["currency", "ccy", "curr"],
    },
    "processor": {
        "txn_id": ["txn_id", "transaction_id", "id", "charge_id", "payment_id"],
        "date": ["date", "created", "created_at", "transaction_date"],
        "type": ["type", "transaction_type", "kind", "reporting_category"],
        "gross": ["gross", "amount", "gross_amount"],
        "fee": ["fee", "fees", "processing_fee", "fee_amount"],
        "net": ["net", "net_amount"],
        "payout_id": ["payout_id", "payout", "transfer_id", "settlement_id", "settlement_batch"],
        "original_txn": ["original_txn", "refund_of", "original_id", "source_id", "parent_id", "charge"],
        "currency": ["currency", "ccy", "curr"],
    },
    "bank": {
        "date": ["date", "posted", "posting_date", "value_date", "transaction_date"],
        "amount": ["amount", "credit", "deposit", "value"],
        "reference": ["reference", "description", "memo", "details", "narrative", "ref", "payee"],
        "currency": ["currency", "ccy", "curr"],
    },
}
REQUIRED = {"donors": ["gift_id", "amount"], "processor": ["txn_id", "gross"], "bank": ["amount", "reference"]}
ONLINE = {"card", "credit card", "debit card", "online", "stripe", "paypal", "web", "ach", "apple pay", "google pay"}
OFFLINE = {"cheque", "check", "cash", "bank transfer", "transfer", "wire", "standing order", "direct deposit"}
REFUNDED = ("refund", "reversed", "charged back", "chargeback")
VOID = {"void", "voided", "cancelled", "canceled", "failed", "declined"}
TOL = Decimal("0.00")


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def money(text):
    """Parse an amount; None if empty, ValueError if unreadable. (12.00) is negative."""
    if text is None:
        return None
    s = str(text).strip()
    if s == "":
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()").strip()
    s = re.sub(r"^[^\d\-\.]+", "", s).replace(",", "").replace(" ", "")
    s = re.sub(r"[^\d\.]+$", "", s) if not s.endswith(".") else s
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    return -value if neg else value


def tokens(text):
    return {t.lower() for t in re.findall(r"[A-Za-z0-9_\-]+", text or "")}


def read(kind, path, mapping):
    """Return (rows as canonical dicts with _row, headers, found columns)."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        raw = list(reader)
    normed = {norm(h): h for h in headers}
    cols = {}
    for canon, actual in mapping.get(kind, {}).items():
        if actual in headers:
            cols[canon] = actual
        elif norm(actual) in normed:
            cols[canon] = normed[norm(actual)]
    for canon, names in ALIASES[kind].items():
        if canon in cols:
            continue
        for n in names:
            if n in normed and normed[n] not in cols.values():
                cols[canon] = normed[n]
                break
    rows = []
    for i, r in enumerate(raw, 2):
        if not any((v or "").strip() for v in r.values() if isinstance(v, str)):
            continue
        row = {c: (r.get(h) or "").strip() for c, h in cols.items()}
        row["_row"] = i
        rows.append(row)
    return rows, headers, cols


def load_threshold(arg):
    if arg is not None:
        try:
            return Decimal(arg), f"--threshold {arg}"
        except InvalidOperation:
            raise ValueError(f"--threshold {arg!r} is not a number")
    try:
        entry = json.loads(THRESHOLD_FILE.read_text(encoding="utf-8"))["threshold"]
        note = "" if entry.get("verified") else ", not verified against the primary source"
        return Decimal(str(entry["value"])), f"references/receipt-threshold.json ({entry.get('rule_name', 'rule not named')}{note})"
    except (OSError, ValueError, KeyError, InvalidOperation):
        return Decimal("250"), "built-in default 250 (references/receipt-threshold.json unreadable)"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--donors", required=True, help="CSV of gifts from the donor database (CRM)")
    p.add_argument("--processor", help="CSV export of the payment processor (charges, refunds, fees, payouts)")
    p.add_argument("--bank", help="CSV of bank statement lines for the same period")
    p.add_argument("--threshold", help="receipt threshold: gifts at or above it need a receipt id")
    p.add_argument("--tolerance", default="0.00", help="largest difference accepted when comparing amounts (default 0.00)")
    p.add_argument("--map", action="append", default=[], metavar="FILE.CANON=HEADER",
                   help="name a column, e.g. donors.amount=\"Gift Amt\" (repeatable)")
    p.add_argument("--list-limit", type=int, default=50, help="most fee lines printed one by one (default 50)")
    args = p.parse_args()

    mapping = {}
    for m in args.map:
        if "=" not in m or "." not in m.split("=", 1)[0]:
            print(f"blocked: --map {m!r} is not FILE.CANON=HEADER")
            return 2
        left, header = m.split("=", 1)
        kind, canon = left.split(".", 1)
        if kind not in ALIASES or canon not in ALIASES[kind]:
            names = "; ".join(f"{k}: {' '.join(v)}" for k, v in ALIASES.items())
            print(f"blocked: --map {left!r} is not a known FILE.CANON; use one of {names}")
            return 2
        mapping.setdefault(kind, {})[canon] = header.strip()
    try:
        tol = Decimal(args.tolerance)
        threshold, threshold_src = load_threshold(args.threshold)
    except (InvalidOperation, ValueError) as exc:
        print(f"blocked: {exc}")
        return 2

    data = {}
    for kind in ("donors", "processor", "bank"):
        path = getattr(args, kind)
        if not path:
            continue
        path = pathlib.Path(path)
        if not path.is_file():
            print(f"blocked: the {kind} file {path} does not exist")
            return 2
        try:
            rows, headers, cols = read(kind, path, mapping)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read the {kind} file {path}: {exc}")
            return 2
        missing = [c for c in REQUIRED[kind] if c not in cols]
        if missing:
            print(f"columns seen in {path.name}: {', '.join(headers) or '(none)'}")
            print(f"blocked: no {', '.join(missing)} column in the {kind} file; name it with --map {kind}.{missing[0]}=<header>")
            return 2
        data[kind] = (rows, cols, path)

    gifts_raw, dcols, dpath = data["donors"]
    if not gifts_raw:
        print(f"blocked: no gifts found in {dpath}")
        return 2
    has_proc, has_bank = "processor" in data, "bank" in data
    print(f"donation reconcile: {len(gifts_raw)} gift rows from {dpath}"
          + (f"; {len(data['processor'][0])} processor rows from {data['processor'][2]}" if has_proc else "; no processor file")
          + (f"; {len(data['bank'][0])} bank lines from {data['bank'][2]}" if has_bank else "; no bank file"))
    print(f"receipt threshold: {threshold} from {threshold_src}; amount tolerance {tol}")

    fails, nv, warns, info, fine, fees = [], [], [], [], [], []

    # --- currencies ---
    currencies = set()
    for kind, (rows, cols, _) in data.items():
        if "currency" in cols:
            currencies.update(r["currency"].upper() for r in rows if r.get("currency"))
    if len(currencies) > 1:
        nv.append(f"more than one currency in the files ({', '.join(sorted(currencies))}); amounts in different "
                  "currencies are compared as plain numbers, so every match is not verified")

    # --- gifts ---
    gifts, seen_ids = [], {}
    unread_refs, unread_deps = set(), set()  # links of gifts whose amount could not be read
    for r in gifts_raw:
        gid = r.get("gift_id") or f"row {r['_row']}"
        if not r.get("gift_id"):
            fails.append(f"{dpath.name} row {r['_row']}: gift has no gift id")
        elif gid in seen_ids:
            fails.append(f"gift {gid}: id used twice (rows {seen_ids[gid]} and {r['_row']})")
        seen_ids.setdefault(gid, r["_row"])
        status = (r.get("status") or "").lower()
        if status in VOID:
            info.append(f"gift {gid}: status {status}, skipped")
            continue
        try:
            amount = money(r.get("amount"))
        except ValueError as exc:
            nv.append(f"gift {gid}: unreadable amount {exc}")
            amount = False
        if amount is None:
            nv.append(f"gift {gid}: no amount")
        if amount is None or amount is False:
            if r.get("processor_ref"):
                unread_refs.add(r["processor_ref"])
            if r.get("deposit_ref"):
                unread_deps.add(r["deposit_ref"])
            continue
        method = (r.get("method") or "").lower()
        if r.get("processor_ref") or method in ONLINE:
            channel = "online"
        elif r.get("deposit_ref") or method in OFFLINE:
            channel = "offline"
        else:
            channel = None
        gifts.append({"id": gid, "amount": amount, "ref": r.get("processor_ref", ""), "dep": r.get("deposit_ref", ""),
                      "receipt": r.get("receipt", ""), "refunded": any(w in status for w in REFUNDED),
                      "channel": channel, "row": r["_row"]})
    for g in gifts:
        if g["channel"] is None:
            fails.append(f"gift {g['id']} ({g['amount']}): unmatched gift, no processor ref and no deposit ref")
        elif g["channel"] == "online" and not g["ref"]:
            fails.append(f"gift {g['id']} ({g['amount']}): online gift with no processor transaction id")

    # --- processor rows ---
    charges, refunds, payouts, transit, ptypes = {}, [], {}, [], set()
    if has_proc:
        prows, pcols, ppath = data["processor"]
        for r in prows:
            tid = r.get("txn_id") or f"row {r['_row']}"
            try:
                gross, fee, net = money(r.get("gross")), money(r.get("fee")), money(r.get("net"))
            except ValueError as exc:
                nv.append(f"processor {tid}: unreadable amount {exc}")
                continue
            if gross is None:
                nv.append(f"processor {tid}: no gross amount")
                continue
            if fee is not None and net is not None:
                if abs(gross - fee - net) > tol:
                    fails.append(f"processor {tid}: gross {gross} - fee {fee} = {gross - fee}, but net says {net}")
            elif fee is not None:
                net = gross - fee
            elif net is not None:
                fee = gross - net
            else:
                fee, net = Decimal(0), gross
                warns.append(f"processor {tid}: no fee or net column value; net taken as gross {gross}")
            kind = (r.get("type") or "").lower()
            is_refund = any(w in kind for w in ("refund", "chargeback", "dispute", "reversal")) or gross < 0
            if is_refund:
                refunds.append({"id": tid, "gross": gross, "fee": fee, "net": net, "orig": r.get("original_txn", ""),
                                "payout": r.get("payout_id", "")})
            elif kind in ("", "charge", "payment", "sale", "donation", "captured", "succeeded"):
                if tid in charges:
                    fails.append(f"processor {tid}: transaction id used twice")
                charges[tid] = {"gross": gross, "fee": fee, "net": net, "payout": r.get("payout_id", "")}
            else:
                ptypes.add(kind)
                warns.append(f"processor {tid}: type '{kind}' is not a charge or refund; counted in its payout only")
            if fee:
                fees.append((tid, gross, fee, net))
            if r.get("payout_id"):
                payouts.setdefault(r["payout_id"], []).append((tid, net))
            else:
                transit.append((tid, net))

        # charges <-> gifts
        by_ref = {}
        for g in gifts:
            if g["ref"]:
                by_ref.setdefault(g["ref"], []).append(g)
        for ref, gs in by_ref.items():
            if len(gs) > 1:
                fails.append(f"processor ref {ref}: recorded on {len(gs)} gifts ({', '.join(x['id'] for x in gs)})")
        matched_charges = 0
        for tid, c in charges.items():
            gs = by_ref.get(tid)
            if not gs and tid in unread_refs:
                nv.append(f"processor charge {tid} ({c['gross']}): its gift has no readable amount, not compared")
            elif not gs:
                fails.append(f"processor charge {tid} ({c['gross']}): unmatched, no gift in the donor database")
            elif gs[0]["amount"] != c["gross"] and abs(gs[0]["amount"] - c["gross"]) > tol:
                fails.append(f"gift {gs[0]['id']}: donor database says {gs[0]['amount']}, processor charge {tid} says {c['gross']}")
            else:
                matched_charges += 1
        refund_origs = {rf["orig"] for rf in refunds if rf["orig"]}
        for g in gifts:
            if g["channel"] == "online" and g["ref"] and g["ref"] not in charges:
                fails.append(f"gift {g['id']} ({g['amount']}): unmatched, processor ref {g['ref']} is not in the processor export")
            if g["refunded"] and g["channel"] == "online" and g["ref"] and g["ref"] not in refund_origs:
                fails.append(f"gift {g['id']}: marked refunded in the donor database, but the processor export has no refund of {g['ref']}")
        if charges:
            fine.append(f"processor charges: {matched_charges} of {len(charges)} match a gift with the same amount")
        # refunds <-> gifts
        for rf in refunds:
            gs = by_ref.get(rf["orig"]) if rf["orig"] else None
            if not gs:
                fails.append(f"processor refund {rf['id']} ({rf['gross']}): not linked to any gift"
                             + (f" (original {rf['orig']} not in the donor database)" if rf["orig"] else " (no original transaction id)"))
                continue
            g = gs[0]
            if not g["refunded"]:
                fails.append(f"processor refund {rf['id']} ({rf['gross']}) of {rf['orig']}: gift {g['id']} is not marked refunded in the donor database")
            if abs(rf["gross"]) != g["amount"]:
                info.append(f"refund {rf['id']}: partial, {abs(rf['gross'])} of gift {g['id']} ({g['amount']})")
        for rf in refunds:
            info.append(f"refund {rf['id']} of {rf['orig'] or '?'}: {rf['gross']} (net {rf['net']})")
    elif any(g["channel"] == "online" for g in gifts):
        n = sum(1 for g in gifts if g["channel"] == "online")
        nv.append(f"{n} online gift(s) not matched: no --processor file given")

    # --- bank ---
    if has_bank:
        brows, bcols, bpath = data["bank"]
        credits, debits = [], 0
        for r in brows:
            try:
                amt = money(r.get("amount"))
            except ValueError as exc:
                nv.append(f"bank row {r['_row']}: unreadable amount {exc}")
                continue
            if amt is None:
                continue
            if amt <= 0:
                debits += 1
                continue
            credits.append({"row": r["_row"], "amount": amt, "ref": r.get("reference", ""),
                            "tokens": tokens(r.get("reference", "")), "used": False})
        if debits:
            info.append(f"bank: {debits} withdrawal line(s) ignored")

        def deposit_for(key):
            k = key.lower()
            hits = [c for c in credits if k in c["tokens"]]
            for c in hits:
                c["used"] = True
            return hits

        for pid, rows in sorted(payouts.items()):
            net = sum((n for _, n in rows), Decimal(0))
            hits = deposit_for(pid)
            if not hits:
                fails.append(f"payout {pid} ({net}, {len(rows)} processor rows): no bank deposit names it")
                continue
            got = sum((c["amount"] for c in hits), Decimal(0))
            if abs(got - net) > tol:
                fails.append(f"payout {pid}: processor net {net}, bank deposit {got} (row {', '.join(str(c['row']) for c in hits)}), off by {got - net}")
            else:
                fine.append(f"payout {pid}: net {net} = bank deposit")
        deposits = {}
        for g in gifts:
            if g["channel"] == "offline":
                if g["dep"]:
                    deposits.setdefault(g["dep"], []).append(g)
                else:
                    fails.append(f"gift {g['id']} ({g['amount']}): unmatched offline gift, no deposit reference")
        for dep, gs in sorted(deposits.items()):
            total = sum((g["amount"] for g in gs), Decimal(0))
            hits = deposit_for(dep)
            if not hits:
                fails.append(f"deposit {dep} ({total}, gifts {', '.join(g['id'] for g in gs)}): no bank deposit names it")
                continue
            got = sum((c["amount"] for c in hits), Decimal(0))
            if dep in unread_deps:
                nv.append(f"deposit {dep}: a gift in it has no readable amount; gifts {total} vs bank {got} not compared")
            elif abs(got - total) > tol:
                fails.append(f"deposit {dep}: gifts add up to {total}, bank deposit {got}, off by {got - total}")
            else:
                fine.append(f"deposit {dep}: {len(gs)} offline gift(s), {total} = bank deposit")
        for c in credits:
            if not c["used"]:
                fails.append(f"bank row {c['row']} ({c['amount']}, '{c['ref']}'): deposit not explained by any payout or gift deposit")
    else:
        if payouts:
            nv.append(f"{len(payouts)} payout(s) not matched to the bank: no --bank file given")
        n = sum(1 for g in gifts if g["channel"] == "offline")
        if n:
            nv.append(f"{n} offline gift(s) not matched to the bank: no --bank file given")
    for tid, net in transit:
        warns.append(f"processor {tid} ({net}): no payout id yet, in transit; reconcile it after the payout")

    # --- receipts ---
    due = [g for g in gifts if g["amount"] >= threshold and not g["refunded"]]
    if "receipt" not in dcols:
        if due:
            nv.append(f"{len(due)} gift(s) at or above {threshold}: no receipt column in the donor file, receipts not verified")
    else:
        missing = [g for g in due if not g["receipt"]]
        for g in missing:
            fails.append(f"gift {g['id']} ({g['amount']}): at or above the threshold {threshold}, no receipt issued")
        seen = {}
        for g in gifts:
            if g["receipt"]:
                seen.setdefault(g["receipt"], []).append(g["id"])
        for rid, ids in seen.items():
            if len(ids) > 1:
                fails.append(f"receipt {rid}: used on {len(ids)} gifts ({', '.join(ids)})")
        if due and not missing:
            fine.append(f"receipts: all {len(due)} gift(s) at or above {threshold} have a receipt id")

    # --- report ---
    total_fees = sum((f for _, _, f, _ in fees), Decimal(0))
    print(f"gifts checked: {len(gifts)}; processor charges {len(charges)}, refunds {len(refunds)}, payouts {len(payouts)}")
    for x in fine:
        print(f"  ok   {x}")
    for x in fails:
        print(f"FAIL {x}")
    for x in nv:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    if has_proc:
        for tid, gross, fee, net in fees[:args.list_limit]:
            print(f"FEE {tid}: gross {gross}, fee {fee}, net {net}")
        if len(fees) > args.list_limit:
            print(f"FEE ... {len(fees) - args.list_limit} more not printed (raise --list-limit)")
        print(f"fees: {len(fees)} row(s), total {total_fees}")
    print("note: matching and arithmetic on the files given; whether a receipt meets your local rules is for a qualified person to confirm")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(nv)} not verified" if nv else ""))
        return 1
    if nv:
        print(f"RESULT not verified: {len(nv)} item(s) could not be checked; the reconciliation is not a pass")
        return 2
    print(f"RESULT pass: {len(gifts)} gifts reconciled, fees {total_fees}, {len(refunds)} refund(s), receipts complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
