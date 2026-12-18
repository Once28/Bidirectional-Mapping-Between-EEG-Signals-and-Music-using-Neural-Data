#!/usr/bin/env python3
"""Check that leave balances roll forward, and test them against the rules in your leave policy file. Read-only.

  leave_balance_check.py balances.csv --policy policy.json
  leave_balance_check.py balances.csv --policy policy.json --tolerance 0.01 --decimals 2
  leave_balance_check.py balances.csv --map employee="Staff #" --map closing="Balance c/f"

The CSV has one row per employee, leave type and period. Columns are found by common names; --map
canonical=header (repeatable) names a column the script missed. Canonical names:
  employee leave_type period opening accrual taken adjustment closing fte reason
employee, leave_type, opening, accrual, taken and closing are needed; adjustment counts as 0 when absent.
period is YYYY-MM or YYYY-MM-DD; without it each employee and leave type can have only one row.

What it checks, per row:
  roll forward  opening + accrual - taken + adjustment = closing, within --tolerance
  continuity    a period's opening = the previous period's closing for the same employee and leave type
  duplicates    the same employee, leave type and period twice
  signs         accrual and taken are not negative (a reversal belongs in adjustment)
With --policy, per leave type in the policy:
  accrual       accrual = accrual_per_period (x fte when pro_rata_by_fte is true and an fte column exists)
  negative      closing below 0 when allow_negative is false, or below negative_limit when it is set
  carry-over    in the first period of the leave year (year_start_month), the opening is at most
                carry_over_cap, and equals the previous closing capped at carry_over_cap
  maximum       closing above max_balance
  reasons       an adjustment with an empty reason column is a warning, not a failure

Policy file (JSON), each rule a bare value or {"value": ..., "source": ..., "checked": ..., "verified": ...}:
  {"policy": "Example leave policy", "version": "2026-01", "year_start_month": 1,
   "leave_types": {"ANNUAL": {"accrual_per_period": "1.75", "carry_over_cap": "5", "max_balance": "30",
                              "allow_negative": false, "negative_limit": "0", "pro_rata_by_fte": true}}}
A leave type the policy does not list, or a rule it leaves out, is reported as not verified for that rule.

It checks your balances against your own policy file. It does not know what the law of any country
requires as a minimum, and it is not employment or legal advice.

Exit codes: 0 = pass, 1 = fail (a balance that does not roll forward, a break in continuity, a duplicate,
            a policy rule broken), 2 = not verified (no policy file, a leave type or rule missing from it,
            an unreadable number or period) or blocked (no file, no rows, columns it cannot map, an
            unreadable policy). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ALIASES = {
    "employee": ["employee_id", "employee", "emp_id", "employee_number", "employee_no", "staff_id", "person_id", "id"],
    "leave_type": ["leave_type", "type", "leave_code", "leave", "absence_type", "plan"],
    "period": ["period", "month", "period_end", "as_of", "pay_period"],
    "opening": ["opening", "opening_balance", "brought_forward", "start_balance", "balance_bf", "b_f"],
    "accrual": ["accrual", "accrued", "earned", "entitlement_accrued"],
    "taken": ["taken", "used", "leave_taken", "days_taken", "hours_taken"],
    "adjustment": ["adjustment", "adjustments", "adj", "manual_adjustment"],
    "closing": ["closing", "closing_balance", "balance", "end_balance", "carried_forward", "balance_cf", "c_f"],
    "fte": ["fte", "fte_ratio", "work_fraction"],
    "reason": ["reason", "adjustment_reason", "note", "notes", "comment"],
}
REQUIRED = ["employee", "leave_type", "opening", "accrual", "taken", "closing"]
RULES = ["accrual_per_period", "carry_over_cap", "max_balance", "allow_negative", "negative_limit", "pro_rata_by_fte"]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def num(text):
    """Parse a number; None if empty, ValueError if unreadable."""
    if text is None:
        return None
    s = str(text).strip().replace(",", "")
    if s == "":
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    return -value if neg else value


def rule_value(entry):
    if isinstance(entry, dict) and "value" in entry:
        return entry["value"], entry.get("verified")
    return entry, None


def map_headers(headers, mapping):
    found = {}
    normed = {norm(h): h for h in headers}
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


def parse_period(text):
    """Return (year, month) or None."""
    m = re.match(r"^(\d{4})-(\d{1,2})(-\d{1,2})?$", (text or "").strip())
    if not m or not 1 <= int(m.group(2)) <= 12:
        return None
    return int(m.group(1)), int(m.group(2))


def load_policy(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("leave_types"), dict):
        raise ValueError("no 'leave_types' object")
    types, unverified = {}, []
    for code, rules in data["leave_types"].items():
        if not isinstance(rules, dict):
            raise ValueError(f"leave type {code} is not an object")
        out = {}
        for r in RULES:
            if r not in rules:
                continue
            val, ver = rule_value(rules[r])
            if ver is False:
                unverified.append(f"{code}.{r}")
            if r in ("allow_negative", "pro_rata_by_fte"):
                if not isinstance(val, bool):
                    raise ValueError(f"{code}.{r} is not true or false")
                out[r] = val
            elif val is None:
                out[r] = None
            else:
                out[r] = num(val)
        types[str(code).strip().upper()] = out
    ysm, _ = rule_value(data.get("year_start_month", 1))
    ysm = int(ysm)
    if not 1 <= ysm <= 12:
        raise ValueError("year_start_month is not 1 to 12")
    return types, ysm, data.get("policy"), data.get("version"), unverified


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("balances", help="CSV of leave balances, one row per employee, leave type and period")
    p.add_argument("--policy", help="JSON leave policy file with accrual, carry-over and negative-balance rules")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--decimals", type=int, default=2, help="decimals balances are rounded to (default 2)")
    p.add_argument("--tolerance", help="largest difference accepted as rounding (default one unit of the last decimal)")
    args = p.parse_args()

    src = pathlib.Path(args.balances)
    if not src.is_file():
        print(f"blocked: {src} does not exist or is not a file")
        return 2
    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = m.split("=", 1)
        if k.strip() not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(ALIASES)}")
            return 2
        mapping[k.strip()] = v.strip()
    unit = Decimal(1).scaleb(-args.decimals)
    try:
        tol = Decimal(args.tolerance) if args.tolerance else unit
    except InvalidOperation:
        print(f"blocked: --tolerance {args.tolerance!r} is not a number")
        return 2
    q = lambda d: d.quantize(unit, rounding=ROUND_HALF_UP)

    policy, ysm, pname, pversion, unverified = None, 1, None, None, []
    if args.policy:
        try:
            policy, ysm, pname, pversion, unverified = load_policy(args.policy)
        except (OSError, ValueError, TypeError) as exc:
            print(f"blocked: cannot read the policy file {args.policy}: {exc}")
            return 2

    try:
        with open(src, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            raw = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    cols = map_headers(headers, mapping)
    missing = [c for c in REQUIRED if c not in cols]
    if missing:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no column for {', '.join(missing)}; name it with --map {missing[0]}=<header>")
        return 2

    fails, nv, warns = [], [], []
    rows = []
    for i, r in enumerate(raw, 2):
        get = lambda c: (r.get(cols[c]) or "").strip() if c in cols else ""
        emp, ltype = get("employee"), get("leave_type").upper()
        if not emp and not any((v or "").strip() for v in r.values()):
            continue
        period = get("period")
        label = f"{emp} {ltype}" + (f" {period}" if period else "") + f" (row {i})"
        vals, bad = {}, []
        for c in ("opening", "accrual", "taken", "adjustment", "closing", "fte"):
            try:
                vals[c] = num(get(c)) if c in cols else None
            except ValueError:
                bad.append(f"{c} {get(c)!r}")
        if not emp or not ltype:
            nv.append(f"NOT VERIFIED row {i}: no employee or leave type")
            continue
        for c in ("opening", "accrual", "taken", "closing"):
            if vals.get(c) is None and not any(b.startswith(c) for b in bad):
                bad.append(f"{c} empty")
        rows.append(dict(i=i, emp=emp, type=ltype, period=period, label=label, bad=bad, reason=get("reason"), **vals))
    if not rows:
        print(f"columns seen: {', '.join(headers)}")
        print(f"blocked: no balance rows found in {src}")
        return 2

    print(f"leave balance check: {len(rows)} rows, {len({r['emp'] for r in rows})} employees, "
          f"leave types {', '.join(sorted({r['type'] for r in rows}))}, from {src}")
    print(f"rounding: {args.decimals} decimals, tolerance {tol}")
    if policy is None:
        print("policy: none given; accrual, carry-over, maximum and negative-balance rules are not checked")
    else:
        print(f"policy: {pname or '(no name)'}, version {pversion or '(not stated)'}, from {args.policy}; "
              f"leave year starts in month {ysm}")
        if unverified:
            print(f"note: {len(unverified)} policy rule(s) marked verified false in the file: "
                  f"{', '.join(unverified[:6])}{' ...' if len(unverified) > 6 else ''}")

    # roll forward and signs
    arith_ok = 0
    for r in rows:
        if r["bad"]:
            nv.append(f"NOT VERIFIED {r['label']}: unreadable {', '.join(r['bad'])}")
            continue
        adj = r["adjustment"] or Decimal(0)
        for c in ("accrual", "taken"):
            if r[c] < 0:
                fails.append(f"FAIL {r['label']}: {c} is negative ({r[c]}); a reversal belongs in adjustment")
        expect = q(r["opening"] + r["accrual"] - r["taken"] + adj)
        diff = abs(expect - r["closing"])
        if diff > tol:
            fails.append(f"FAIL {r['label']}: closing says {q(r['closing'])}, opening {q(r['opening'])} + accrual "
                         f"{q(r['accrual'])} - taken {q(r['taken'])} + adjustment {q(adj)} = {expect} "
                         f"(off by {q(diff)})")
        else:
            arith_ok += 1
            if diff:
                warns.append(f"WARN {r['label']}: rounding difference of {diff} accepted")
        if adj and "reason" in cols and not r["reason"]:
            warns.append(f"WARN {r['label']}: adjustment of {q(adj)} has no reason")

    # duplicates and continuity
    groups = {}
    for r in rows:
        groups.setdefault((r["emp"], r["type"]), []).append(r)
    continuity_ok = True
    for (emp, ltype), grp in groups.items():
        seen = {}
        for r in grp:
            key = r["period"]
            if key in seen:
                fails.append(f"FAIL {r['label']}: duplicate of row {seen[key]} (same employee, leave type and period)")
            else:
                seen[key] = r["i"]
        if len(grp) < 2:
            continue
        if any(not r["period"] for r in grp):
            continue  # already reported as duplicates
        if any(parse_period(r["period"]) is None for r in grp):
            nv.append(f"NOT VERIFIED {emp} {ltype}: a period is not YYYY-MM, so continuity was not checked")
            continuity_ok = False
            continue
        ordered = sorted(grp, key=lambda r: parse_period(r["period"]))
        for prev, cur in zip(ordered, ordered[1:]):
            if prev["bad"] or cur["bad"] or prev["period"] == cur["period"]:
                continue
            (py, pm), (cy, cm) = parse_period(prev["period"]), parse_period(cur["period"])
            if (cy * 12 + cm) - (py * 12 + pm) != 1:
                warns.append(f"WARN {emp} {ltype}: no row between {prev['period']} and {cur['period']}")
                continue
            expect = prev["closing"]
            rules = (policy or {}).get(ltype, {})
            cap = rules.get("carry_over_cap")
            year_start = cm == ysm
            if year_start and cap is not None and expect > cap:
                expect = cap
            capped = year_start and cap is not None and prev["closing"] > cap
            cur["_prev_closing"] = prev["closing"]
            if abs(q(cur["opening"]) - q(expect)) > tol:
                if capped and cur["opening"] > cap:
                    continue  # reported by the carry-over check below
                if year_start and cap is None and cur["opening"] < prev["closing"]:
                    nv.append(f"NOT VERIFIED {cur['label']}: opening {q(cur['opening'])} is below the closing "
                              f"{q(prev['closing'])} of {prev['period']} at the start of the leave year; no "
                              f"carry_over_cap for {ltype} to check it against")
                    continue
                continuity_ok = False
                fails.append(f"FAIL {cur['label']}: opening {q(cur['opening'])} does not follow the closing "
                             f"{q(prev['closing'])} of {prev['period']}"
                             + (f" capped at {q(cap)} (expected {q(expect)})" if capped else ""))
            elif capped:
                warns.append(f"INFO {cur['label']}: {q(prev['closing'] - cap)} above the carry-over cap of {q(cap)} "
                             f"was not carried into the new leave year")

    # policy rules
    policy_ok = 0
    if policy is not None:
        no_type = sorted({r["type"] for r in rows if r["type"] not in policy})
        for t in no_type:
            nv.append(f"NOT VERIFIED leave type {t}: not in the policy file, so its rules were not checked")
        for r in rows:
            rules = policy.get(r["type"])
            if rules is None or r["bad"]:
                continue
            before = len(fails)
            per = rules.get("accrual_per_period")
            if "accrual_per_period" not in rules:
                nv.append(f"NOT VERIFIED {r['label']}: the policy has no accrual_per_period for {r['type']}")
            elif per is not None:
                expect = per
                if rules.get("pro_rata_by_fte"):
                    if r["fte"] is None:
                        nv.append(f"NOT VERIFIED {r['label']}: pro rata by FTE but no fte value")
                        expect = None
                    else:
                        expect = per * r["fte"]
                if expect is not None and abs(q(r["accrual"]) - q(expect)) > tol:
                    fails.append(f"FAIL {r['label']}: accrual {q(r['accrual'])}, the policy gives {q(expect)}"
                                 + (f" ({per} x fte {r['fte']})" if rules.get("pro_rata_by_fte") else ""))
            closing = r["closing"]
            if "allow_negative" not in rules and "negative_limit" not in rules:
                if closing < 0:
                    nv.append(f"NOT VERIFIED {r['label']}: closing {q(closing)} is negative and the policy has no "
                              f"allow_negative rule for {r['type']}")
            elif closing < 0:
                limit = rules.get("negative_limit")
                if rules.get("allow_negative") is False:
                    fails.append(f"FAIL {r['label']}: closing {q(closing)} is negative; the policy does not allow "
                                 f"negative {r['type']} balances")
                elif limit is not None and closing < limit:
                    fails.append(f"FAIL {r['label']}: closing {q(closing)} is below the negative limit {q(limit)}")
            cap = rules.get("carry_over_cap")
            pp = parse_period(r["period"]) if r["period"] else None
            if cap is not None and pp and pp[1] == ysm and r["opening"] > cap:
                came = r.get("_prev_closing")
                fails.append(f"FAIL {r['label']}: opening {q(r['opening'])} is above the carry-over cap {q(cap)}"
                             + (f" (previous closing {q(came)}; expected {q(min(came, cap))})" if came is not None
                                else ""))
            mx = rules.get("max_balance")
            if mx is not None and closing > mx:
                fails.append(f"FAIL {r['label']}: closing {q(closing)} is above the maximum balance {q(mx)}")
            if len(fails) == before:
                policy_ok += 1
    else:
        nv.append("NOT VERIFIED policy rules: no --policy file, so accrual rates, carry-over caps, maximum and "
                  "negative balances were not checked")
        for r in rows:
            if not r["bad"] and r["closing"] < 0:
                nv.append(f"NOT VERIFIED {r['label']}: closing {q(r['closing'])} is negative; no policy to say "
                          f"whether that is allowed")

    for line in fails + nv + warns:
        print(line)
    checked = len([r for r in rows if not r["bad"]])
    print(f"roll forward: {arith_ok} of {checked} readable rows add up; "
          f"continuity {'ok' if continuity_ok and not any('does not follow' in f for f in fails) else 'broken'}")
    if policy is not None:
        print(f"policy: {policy_ok} rows meet every rule that applied")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s) in {len({f.split(':')[0] for f in fails})} place(s)")
        return 1
    if nv:
        print(f"RESULT not verified: {len(nv)} item(s) could not be checked")
        return 2
    print(f"RESULT pass: {len(rows)} rows roll forward and meet the policy")
    return 0


if __name__ == "__main__":
    sys.exit(main())
