#!/usr/bin/env python3
"""Check claims for required fields and documents per claim type, date order and loss dates inside cover. Read-only.

  claim_completeness.py claims.csv                          one row per claim
  claim_completeness.py claims.json                         a list of claim objects (or {"claims": [...]})
  claim_completeness.py claims.csv --checklist my-checklist.json --documents docs.csv --as-of 2026-12-10
  claim_completeness.py claims.csv --map claim_id="Claim Ref" --map loss_date="Date of incident"

What it checks, per claim:
  fields      the fields the checklist lists for every claim (common_fields) and for the claim's type are filled
  documents   the documents the checklist lists for the claim's type were received: a documents column on the
              claim ("claim form; police report", split on ; or |) and/or a --documents CSV (claim_id, document)
  date order  policy start <= loss date <= report date <= payment date (payment date only when given)
  cover       loss date between policy start and policy end (both inclusive)
  future      no loss, report or payment date after --as-of (default today)
  duplicates  each claim id appears once
  amounts     claimed and paid amounts, when given, are readable and not negative (Decimal, no float)
A claim type that is not in the checklist, an unreadable date, or a missing policy start or end date makes that part
NOT VERIFIED: it is listed and never counted as a pass.

The checklist is the user's own file. references/claim-checklist.json is a small made-up example: its claim
types and document names are not any insurer's or regulator's list. The script prints the checklist version it
used. It checks completeness and dates only; it does not decide whether a claim is covered or should be paid.
Not legal or claims-handling advice; a qualified claims handler signs off.

Checklist (JSON): {"version": "...", "common_fields": ["claim_id", ...],
  "types": {"motor-accident": {"fields": [...], "documents": [...]}}}
Each value may also be wrapped as {"value": ..., "source": ..., "checked": ..., "verified": ...}.
Dates are YYYY-MM-DD unless --date-format is given.
Canonical columns: claim_id claim_type policy_number policy_start policy_end loss_date report_date payment_date
claimed_amount paid_amount documents. Other checklist fields are matched to headers by name.

Exit codes: 0 = pass, 1 = fail (missing field or document, dates out of order, loss outside cover, future date,
            duplicate id, negative amount),
            2 = not verified (unknown claim type, unreadable date or amount, no policy start or end)
                or blocked (no claims, no claim id or claim type column, unreadable checklist).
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
DEFAULT_CHECKLIST = HERE.parent / "references" / "claim-checklist.json"

ALIASES = {
    "claim_id": ["claim_id", "claim_number", "claim_no", "claim_ref", "claim_reference", "claim"],
    "claim_type": ["claim_type", "type", "peril", "cover_type", "loss_type"],
    "policy_number": ["policy_number", "policy_no", "policy_id", "policy"],
    "policy_start": ["policy_start", "cover_start", "inception_date", "inception", "policy_from", "start_date"],
    "policy_end": ["policy_end", "cover_end", "expiry_date", "expiry", "policy_to", "end_date"],
    "loss_date": ["loss_date", "date_of_loss", "incident_date", "accident_date", "event_date"],
    "report_date": ["report_date", "reported_date", "notification_date", "notified_date", "fnol_date", "reported"],
    "payment_date": ["payment_date", "paid_date", "settlement_date", "paid_on"],
    "claimed_amount": ["claimed_amount", "amount_claimed", "claim_amount", "reserve"],
    "paid_amount": ["paid_amount", "amount_paid", "settled_amount", "payment"],
    "documents": ["documents", "docs", "documents_received", "attachments"],
}
ORDER = [("policy_start", "policy start"), ("loss_date", "loss date"), ("report_date", "report date"),
         ("payment_date", "payment date")]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def unwrap(v):
    return v.get("value") if isinstance(v, dict) and "value" in v else v


def load_checklist(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("types"), dict) or not data["types"]:
        raise ValueError("no 'types' object with at least one claim type")
    common = unwrap(data.get("common_fields")) or []
    types = {}
    for name, entry in data["types"].items():
        entry = unwrap(entry)
        if not isinstance(entry, dict):
            raise ValueError(f"type {name!r} is not an object")
        fields, docs = unwrap(entry.get("fields")) or [], unwrap(entry.get("documents")) or []
        if not isinstance(fields, list) or not isinstance(docs, list):
            raise ValueError(f"type {name!r}: fields and documents are lists")
        types[norm(name)] = (name, [norm(f) for f in fields], [str(d) for d in docs])
    if not isinstance(common, list):
        raise ValueError("common_fields is a list")
    return str(data.get("version", "not stated")), [norm(f) for f in common], types


def money(text):
    if text is None or str(text).strip() == "":
        return None
    s = re.sub(r"^[^\d\-\(\.]+", "", str(text).strip()).replace(",", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    try:
        v = Decimal(s.strip("()"))
    except InvalidOperation:
        raise ValueError(text)
    return -v if neg else v


def split_docs(text):
    if not text:
        return set()
    return {norm(d) for d in re.split(r"[;|]", str(text)) if d.strip()}


def read_rows(src):
    """Return (rows as dicts of normalized header -> text, original headers)."""
    if src.suffix.lower() == ".json":
        data = json.loads(src.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("claims", [data])
        if not isinstance(data, list):
            raise ValueError("expected a list of claims")
        rows, headers = [], []
        for item in data:
            if not isinstance(item, dict):
                continue
            row = {}
            for k, v in item.items():
                if k not in headers:
                    headers.append(k)
                if isinstance(v, list):
                    v = "; ".join(str(x) for x in v)
                row[norm(k)] = "" if v is None else str(v).strip()
            rows.append(row)
        return rows, headers
    with open(src, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = [{norm(k): (v or "").strip() for k, v in r.items() if k is not None} for r in reader]
    return rows, headers


def resolve(headers, mapping):
    """canonical -> normalized header present in the rows."""
    normed = {norm(h) for h in headers}
    found = {}
    for canon, actual in mapping.items():
        if norm(actual) in normed:
            found[canon] = norm(actual)
    for canon, names in ALIASES.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and n not in found.values():
                found[canon] = n
                break
    return found


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("claims", help="a CSV with one row per claim, or a JSON list of claims")
    p.add_argument("--checklist", help="JSON checklist of fields and documents per claim type "
                                       "(default: the made-up example in references/claim-checklist.json)")
    p.add_argument("--documents", help="CSV of received documents: one row per document, columns claim_id and document")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--as-of", help="date after which a loss, report or payment date is in the future (default today)")
    p.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the dates (default %%Y-%%m-%%d)")
    args = p.parse_args()

    src = pathlib.Path(args.claims)
    if not src.is_file():
        print(f"blocked: {src} does not exist or is not a file")
        return 2
    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = (x.strip() for x in m.split("=", 1))
        if k not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(ALIASES)}")
            return 2
        mapping[k] = v
    try:
        as_of = datetime.date.fromisoformat(args.as_of) if args.as_of else datetime.date.today()
    except ValueError:
        print(f"blocked: --as-of {args.as_of!r} is not YYYY-MM-DD")
        return 2
    cl_path = pathlib.Path(args.checklist) if args.checklist else DEFAULT_CHECKLIST
    try:
        version, common, types = load_checklist(cl_path)
    except (OSError, ValueError) as exc:
        print(f"blocked: cannot use the checklist {cl_path}: {exc}")
        return 2
    try:
        rows, headers = read_rows(src)
    except (OSError, UnicodeDecodeError, ValueError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    cols = resolve(headers, mapping)
    for need in ("claim_id", "claim_type"):
        if need not in cols:
            print(f"columns seen: {', '.join(headers) or '(none)'}")
            print(f"blocked: no {need.replace('_', ' ')} column found; name it with --map {need}=<header>")
            return 2
    rows = [r for r in rows if r.get(cols["claim_id"])]
    if not rows:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no claims found in {src}")
        return 2

    extra_docs = {}
    if args.documents:
        try:
            drows, dheads = read_rows(pathlib.Path(args.documents))
        except (OSError, UnicodeDecodeError, ValueError, csv.Error) as exc:
            print(f"blocked: cannot read the documents file {args.documents}: {exc}")
            return 2
        dcols = resolve(dheads, {})
        dname = next((n for n in ("document", "document_type", "doc", "doc_type", "documents") if n in {norm(h) for h in dheads}), None)
        if "claim_id" not in dcols or not dname:
            print(f"columns seen in {args.documents}: {', '.join(dheads) or '(none)'}")
            print("blocked: the documents file needs a claim id column and a document column")
            return 2
        for r in drows:
            if r.get(dcols["claim_id"]) and r.get(dname):
                extra_docs.setdefault(r[dcols["claim_id"]], set()).add(norm(r[dname]))

    def value(row, field):
        key = cols.get(field, field)
        return (row.get(key) or "").strip()

    def date(text):
        if not text:
            return None
        return datetime.datetime.strptime(text.strip()[:10] if args.date_format == "%Y-%m-%d" else text.strip(),
                                          args.date_format).date()

    print(f"claim completeness: {len(rows)} claims from {src}")
    print(f"checklist: {cl_path} (version {version}); {len(types)} claim types: "
          + ", ".join(t[0] for t in types.values()))
    if cl_path.resolve() == DEFAULT_CHECKLIST.resolve():
        print("note: this is the made-up example checklist; use your own with --checklist for real claims")
    print(f"dates checked against {as_of}; date order: policy start <= loss <= report <= payment; loss inside cover")
    fails, unverified, warns = [], [], []
    counts = {}
    for r in rows:
        counts[value(r, "claim_id")] = counts.get(value(r, "claim_id"), 0) + 1
    for cid, n in counts.items():
        if n > 1:
            fails.append(f"{cid}: duplicate claim id, {n} rows")
    clean = 0
    for r in rows:
        cid = value(r, "claim_id")
        bad, nv = [], []
        ctype = value(r, "claim_type")
        entry = types.get(norm(ctype)) if ctype else None
        fields_needed = list(common)
        docs_needed = []
        if not ctype:
            bad.append("no claim type")
        elif entry is None:
            nv.append(f"claim type {ctype!r} is not in the checklist, so its fields and documents are not checked")
        else:
            fields_needed += [f for f in entry[1] if f not in fields_needed]
            docs_needed = entry[2]
        missing = [f for f in fields_needed if not value(r, f) and f != "claim_type"]
        if missing:
            bad.append(f"missing field(s): {', '.join(missing)}")
        have = split_docs(value(r, "documents")) | extra_docs.get(cid, set())
        lacking = [d for d in docs_needed if norm(d) not in have]
        if lacking:
            bad.append(f"missing document(s) for {entry[0]}: {', '.join(lacking)}")
        # dates
        dates = {}
        for key, label in ORDER + [("policy_end", "policy end")]:
            try:
                dates[key] = date(value(r, key))
            except ValueError:
                nv.append(f"unreadable {label} {value(r, key)!r}")
                dates[key] = "?"
        known = [(k, lbl, dates[k]) for k, lbl in ORDER if isinstance(dates.get(k), datetime.date)]
        for (k1, l1, d1), (k2, l2, d2) in zip(known, known[1:]):
            if d2 < d1:
                bad.append(f"{l2} {d2} is before the {l1} {d1}")
        loss, start, end = dates.get("loss_date"), dates.get("policy_start"), dates.get("policy_end")
        if isinstance(loss, datetime.date):
            if isinstance(end, datetime.date) and isinstance(start, datetime.date) and end < start:
                bad.append(f"policy end {end} is before the policy start {start}")
            elif isinstance(end, datetime.date) and loss > end:
                bad.append(f"loss date {loss} is after the policy end {end}: outside cover")
            elif end is None:
                nv.append("no policy end date, so cover at the loss date is not checked")
            if isinstance(start, datetime.date) and loss < start:
                bad.append(f"loss date {loss} is before the policy start {start}: outside cover")
            elif start is None:
                nv.append("no policy start date, so cover at the loss date is not checked")
        for k, lbl in ORDER[1:]:
            d = dates.get(k)
            if isinstance(d, datetime.date) and d > as_of:
                bad.append(f"{lbl} {d} is after {as_of}")
        # amounts
        for k in ("claimed_amount", "paid_amount"):
            try:
                amt = money(value(r, k))
            except ValueError as exc:
                nv.append(f"unreadable {k.replace('_', ' ')} {exc}")
                continue
            if amt is not None and amt < 0:
                bad.append(f"{k.replace('_', ' ')} {amt} is negative")
        if value(r, "payment_date") and "paid_amount" in cols and not value(r, "paid_amount"):
            warns.append(f"{cid}: payment date given but no paid amount")
        if value(r, "paid_amount") and not value(r, "payment_date") and "payment_date" in cols:
            warns.append(f"{cid}: paid amount given but no payment date")
        for b in bad:
            fails.append(f"{cid}: {b}")
        for n in nv:
            unverified.append(f"{cid}: {n}")
        if not bad and not nv and counts[cid] == 1:
            clean += 1

    print(f"checked and complete: {clean} of {len(rows)} claims")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    print("note: completeness and dates only, against the checklist above; whether a claim is covered or payable is not decided")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those claims are not a pass")
        return 2
    print(f"RESULT pass: {len(rows)} claims complete, dates in order and losses inside cover")
    return 0


if __name__ == "__main__":
    sys.exit(main())
