#!/usr/bin/env python3
"""Check an executed batch record (CSV, one row per step) for unsigned steps, missing second-person checks,
values outside their limits without a deviation, and timestamps out of order. Read-only.

  batch_record_check.py batch.csv
  batch_record_check.py batch.csv --verify-all                 every step needs a second person
  batch_record_check.py batch.csv --verify-steps 4,7,12        these steps need a second person
  batch_record_check.py batch.csv --map step="Step #" --map performed_by="Done By"

What it checks, per step (row):
  step        a step id is present and not used twice
  performed   the step is performed (status says so; with a blank status, a performer or a time is recorded) and
              signed: performed_by and performed_at are filled. A step marked N/A needs a comment or
              a deviation reference. A step not performed is a failure.
  verified    where a second person is required (a verification_required column, --verify-all or
              --verify-steps): verified_by is filled, is not the performer, and verified_at is not
              before performed_at
  limits      the recorded value is a number inside lower_limit..upper_limit (inclusive); a value
              outside without a deviation reference is a failure; with one, it is listed for review.
              A limit with no recorded value is a failure; a value that is not a number is not verified.
  order       each step's performed_at is not earlier than the step recorded before it (file order)
Without a verification_required column and without --verify-all/--verify-steps, which steps need a second
person is not known: that check ends as not verified (rows that do name a verifier are still checked).

Rule data (status words, deviation pattern, the rule set named) is in references/batch-record-rules.json.
It reads like 21 CFR 211.188 / 211.192 and EU GMP Chapter 4, but is an example set, not verified against
the current text. This is a data check of the record, not batch release or regulatory advice; QA or the
Qualified Person signs off.

Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: step description performed_by performed_at verify_required verified_by verified_at value
unit lower_limit upper_limit deviation status comment.
Times: YYYY-MM-DD HH:MM[:SS] or ISO 8601 with T and an optional offset, or --time-format.

Exit codes: 0 = pass, 1 = fail (unsigned or not performed step, missing or same-person verification,
            out-of-limit value without deviation, missing value, times out of order, duplicate step),
            2 = not verified (a check whose column or value is missing or unreadable)
                or blocked (no file, no rows, columns it cannot map). The last line printed is the result.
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
RULES_FILE = HERE.parent / "references" / "batch-record-rules.json"

ALIASES = {
    "step": ["step", "step_no", "step_number", "step_id", "step_num", "seq", "sequence", "operation_no"],
    "description": ["description", "instruction", "step_description", "operation", "activity"],
    "performed_by": ["performed_by", "done_by", "operator", "signed_by", "signature", "performer", "executed_by"],
    "performed_at": ["performed_at", "done_at", "timestamp", "date_time", "datetime", "performed_on", "executed_at",
                     "signed_at", "time"],
    "verify_required": ["verify_required", "verification_required", "second_check", "requires_verification",
                        "second_person_required", "double_check", "critical"],
    "verified_by": ["verified_by", "checked_by", "second_person", "verifier", "witness", "witnessed_by"],
    "verified_at": ["verified_at", "checked_at", "verified_on", "witnessed_at"],
    "value": ["value", "recorded_value", "result", "reading", "actual", "measured"],
    "unit": ["unit", "units", "uom"],
    "lower_limit": ["lower_limit", "low_limit", "min", "lsl", "limit_low", "lower", "minimum"],
    "upper_limit": ["upper_limit", "high_limit", "max", "usl", "limit_high", "upper", "maximum"],
    "deviation": ["deviation", "deviation_ref", "deviation_no", "deviation_id", "dev_ref", "nc_ref", "deviation_number"],
    "status": ["status", "step_status", "state"],
    "comment": ["comment", "comments", "remarks", "remark", "note", "notes"],
}


def norm(h):
    return re.sub(r"[^a-z0-9]+", "_", (h or "").strip().lower()).strip("_")


def load_rules():
    try:
        data = json.loads(RULES_FILE.read_text())
    except (OSError, ValueError) as exc:
        return None, f"cannot read {RULES_FILE.name}: {exc}"
    return data, None


def parse_time(text, fmt):
    s = (text or "").strip()
    if not s:
        return None
    if fmt:
        try:
            return datetime.datetime.strptime(s, fmt)
        except ValueError:
            return "bad"
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        pass
    for f in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.datetime.strptime(s, f)
        except ValueError:
            continue
    return "bad"


def num(text):
    s = (text or "").strip().replace(",", "")
    if not s:
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return "bad"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("record", type=pathlib.Path, help="batch record CSV, one row per step")
    ap.add_argument("--verify-all", action="store_true", help="every performed step needs a second person")
    ap.add_argument("--verify-steps", default="", help="comma-separated step ids that need a second person")
    ap.add_argument("--map", action="append", default=[], metavar="canonical=header", help="name a column")
    ap.add_argument("--time-format", default="", help="strptime format for the time columns")
    args = ap.parse_args()

    rules, err = load_rules()
    if err:
        print(f"blocked: {err}")
        return 2
    print(f"Rule set (from {RULES_FILE.name}, verified={rules['rule_set'].get('verified')}): "
          f"{rules['rule_set']['value']}")
    if not rules["rule_set"].get("verified"):
        print("  note: the rule data is an example set not checked against the current text")
    req_words = {w.lower() for w in rules["second_person_required_values"]["value"]}
    done_words = {w.lower() for w in rules["performed_status_values"]["value"]}
    na_words = {w.lower() for w in rules["not_applicable_status_values"]["value"]}
    dev_pat = re.compile(rules["deviation_reference_pattern"]["value"])

    if not args.record.exists():
        print(f"blocked: {args.record} does not exist")
        return 2
    if args.record.is_dir():
        print(f"blocked: {args.record} is a folder; give the batch record CSV")
        return 2
    try:
        with open(args.record, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {args.record}: {exc}")
        return 2
    if not headers or not rows:
        print(f"blocked: no steps in {args.record}")
        return 2

    col = {}
    by_norm = {norm(h): h for h in headers}
    for canon, names in ALIASES.items():
        for n in names:
            if n in by_norm:
                col[canon] = by_norm[n]
                break
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not canonical=header")
            return 2
        canon, header = (p.strip() for p in m.split("=", 1))
        if canon not in ALIASES:
            print(f"blocked: --map {canon!r} is not a canonical name ({' '.join(ALIASES)})")
            return 2
        if header not in headers:
            print(f"blocked: --map header {header!r} is not in the file; columns seen: {', '.join(headers)}")
            return 2
        col[canon] = header
    missing = [c for c in ("step", "performed_by", "performed_at") if c not in col]
    if missing:
        print(f"columns seen: {', '.join(headers)}")
        print(f"blocked: cannot find column(s) {', '.join(missing)}; name them with "
              + " ".join(f"--map {c}=\"<header>\"" for c in missing))
        return 2
    print(f"Read {len(rows)} step(s) from {args.record}; columns used: "
          + ", ".join(f"{k}={v!r}" for k, v in col.items()))

    def get(row, canon):
        h = col.get(canon)
        return (row.get(h) or "").strip() if h else ""

    fails, notver, warns, review = [], [], [], []
    verify_steps = {s.strip() for s in args.verify_steps.split(",") if s.strip()}
    verify_known = args.verify_all or bool(verify_steps) or "verify_required" in col
    if not verify_known:
        notver.append("second-person requirement: no verification_required column and no --verify-all or "
                      "--verify-steps; which steps need a second person is not known")
    has_limits = "lower_limit" in col or "upper_limit" in col
    if has_limits and "value" not in col:
        notver.append("limits: limit columns found but no value column")
    if not has_limits:
        warns.append("no limit columns: recorded values were not compared with limits")
    if "deviation" not in col and has_limits:
        warns.append("no deviation column: any out-of-limit value counts as having no deviation reference")

    seen = {}
    prev_t, prev_step = None, None
    aware_kinds = set()
    counts = {"performed": 0, "na": 0, "verified_checked": 0, "limits_checked": 0}
    for i, row in enumerate(rows, start=2):
        step = get(row, "step")
        label = f"step {step}" if step else f"row {i}"
        where = f"{label} (row {i})"
        if not step:
            fails.append(f"{where}: no step id")
        elif step in seen:
            fails.append(f"{where}: duplicate step id, also on row {seen[step]}")
        else:
            seen[step] = i
        status = get(row, "status").lower()
        by, at_text = get(row, "performed_by"), get(row, "performed_at")
        comment, dev = get(row, "comment"), get(row, "deviation")
        if status in na_words:
            counts["na"] += 1
            if not (comment or dev):
                fails.append(f"{where}: marked N/A with no comment or deviation reference")
            continue
        if status and status not in done_words:
            fails.append(f"{where}: not performed (status {get(row, 'status')!r})")
            continue
        if not status and not by and not at_text:
            fails.append(f"{where}: not performed (no status, no performer and no time)")
            continue
        counts["performed"] += 1
        if not by:
            fails.append(f"{where}: not signed (performed_by empty)")
        at = parse_time(at_text, args.time_format)
        if at is None:
            fails.append(f"{where}: no performed_at time")
        elif at == "bad":
            notver.append(f"{where}: performed_at {at_text!r} is not a readable time")
            at = None
        else:
            aware_kinds.add(at.tzinfo is not None)
            if len(aware_kinds) > 1:
                notver.append(f"{where}: times mix with and without a UTC offset; order not checked from here")
                prev_t = None
                aware_kinds = {at.tzinfo is not None}
            elif prev_t is not None and at < prev_t:
                fails.append(f"{where}: performed_at {at_text} is before {prev_step} ({prev_t_text})")
            if prev_t is None or at >= prev_t:
                prev_t, prev_step, prev_t_text = at, label, at_text

        need = args.verify_all or step in verify_steps or get(row, "verify_required").lower() in req_words
        vby, vat_text = get(row, "verified_by"), get(row, "verified_at")
        if need or vby:
            counts["verified_checked"] += 1
            if need and "verified_by" not in col:
                notver.append(f"{where}: second person required but the file has no verified_by column")
            elif need and not vby:
                fails.append(f"{where}: second-person verification required, verified_by empty")
            if vby and by and vby.lower() == by.lower():
                fails.append(f"{where}: verified by the same person who performed it ({vby})")
            if vby and "verified_at" in col:
                vat = parse_time(vat_text, args.time_format)
                if vat is None:
                    fails.append(f"{where}: verified_by {vby} has no verified_at time")
                elif vat == "bad":
                    notver.append(f"{where}: verified_at {vat_text!r} is not a readable time")
                elif at is not None and (vat.tzinfo is None) == (at.tzinfo is None) and vat < at:
                    fails.append(f"{where}: verified_at {vat_text} is before performed_at {at_text}")

        if has_limits and "value" in col:
            lo_t, hi_t, v_t = get(row, "lower_limit"), get(row, "upper_limit"), get(row, "value")
            if lo_t or hi_t:
                counts["limits_checked"] += 1
                lo, hi, v = num(lo_t), num(hi_t), num(v_t)
                unit = get(row, "unit")
                if "bad" in (lo, hi):
                    notver.append(f"{where}: limit {lo_t!r}..{hi_t!r} is not a number")
                elif v is None:
                    fails.append(f"{where}: limits {lo_t or '-'}..{hi_t or '-'} set but no value recorded")
                elif v == "bad":
                    notver.append(f"{where}: value {v_t!r} is not a number; limits {lo_t or '-'}..{hi_t or '-'}")
                else:
                    out = (lo is not None and v < lo) or (hi is not None and v > hi)
                    rng = f"{lo_t or '-'}..{hi_t or '-'}{(' ' + unit) if unit else ''}"
                    if out and not dev:
                        fails.append(f"{where}: value {v_t} outside {rng} with no deviation reference")
                    elif out:
                        review.append(f"{where}: value {v_t} outside {rng}, deviation {dev}")
                        if not dev_pat.match(dev):
                            warns.append(f"{where}: deviation reference {dev!r} does not match the example pattern")
                    elif dev:
                        warns.append(f"{where}: deviation {dev} on a value inside limits")

    print(f"Steps: {len(rows)}, performed {counts['performed']}, N/A {counts['na']}; "
          f"second-person checks looked at: {counts['verified_checked']}; values with limits: "
          f"{counts['limits_checked']}")
    for f in fails:
        print(f"FAIL {f}")
    for n in notver:
        print(f"NOT VERIFIED {n}")
    for r in review:
        print(f"REVIEW {r}")
    for w in warns:
        print(f"WARN {w}")
    print("Not batch release or regulatory advice; QA or the Qualified Person signs off.")
    if fails:
        print(f"RESULT fail: {len(fails)} finding(s)")
        return 1
    if notver:
        print(f"RESULT not verified: {len(notver)} check(s) could not run")
        return 2
    print(f"All {len(rows)} steps performed or N/A with a reason, signed, verified where required, in limits and in order")
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
