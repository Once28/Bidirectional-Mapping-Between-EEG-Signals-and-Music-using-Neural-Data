#!/usr/bin/env python3
"""Reconcile headcount for one period across an HR roster, a payroll register and finance cost centres. Read-only.

  headcount_reconcile.py --hr roster.csv --payroll register.csv --finance cost-centres.csv --period 2026-11
  headcount_reconcile.py --hr roster.csv --payroll register.csv --finance cc.csv --start 2026-11-01 --end 2026-11-30
  headcount_reconcile.py ... --rules my-rules.json
  headcount_reconcile.py ... --map hr:employee_id="Staff No" --map finance:headcount="Heads"

What it checks:
  roster      each employee id once; hire and termination dates readable; each status in the rules file
  people      everyone employed on some day of the period (and not on an unpaid status) is in the payroll
              register; everyone paid is on the roster
  leavers     nobody whose termination date is before the period start is paid (a final payment within
              final_pay_grace_days of leaving is a warning); nobody hired after the period end is paid
  register    each employee id paid once; a TOTAL row, if present, equals the sum of the amounts
  cost centre a person's cost centre on the roster matches the one on the register
  totals      per cost centre: the finance headcount equals the roster headcount (people employed on the
              period end, or on any day, per headcount_basis), and the finance cost equals the sum of the
              register amounts; a finance TOTAL row equals the sum of its rows
A register row with an amount of 0 counts as not paid. Ids are quoted in the output; names are never printed.

Rules file (JSON): active_statuses, unpaid_statuses, terminated_statuses, headcount_basis (period_end or
any_day), final_pay_grace_days; each as {"value": ...} or a plain value. Without --rules the example file in
references/reconcile-rules.json is used and its name is printed. It checks the files against that rule set
only: not employment law, not an accounting standard. Not legal, tax or employment advice.

Columns are found by common names; --map FILE:CANON=HEADER (FILE is hr, payroll or finance; repeatable)
names a column the script missed. Canonical names:
  hr       employee_id status hire_date termination_date cost_centre
  payroll  employee_id cost_centre amount
  finance  cost_centre headcount cost
Dates are YYYY-MM-DD unless --date-format is given.

Exit codes: 0 = pass, 1 = fail (a person on one list but not another, a leaver paid, a duplicate id, a cost
            centre that differs, a total that does not tie), 2 = not verified (no finance file, an unknown
            status, an unreadable date or amount) or blocked (a missing file, no period, columns it cannot
            map). The last line printed is the result.
"""
import argparse
import calendar
import csv
import datetime
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT_RULES = HERE.parent / "references" / "reconcile-rules.json"

ID_NAMES = ["employee_id", "emp_id", "employee_no", "employee_number", "staff_id", "staff_no", "person_id",
            "worker_id", "id"]
CC_NAMES = ["cost_centre", "cost_center", "cost_centre_code", "cost_center_code", "cc", "cost_code"]
ALIASES = {
    "hr": {
        "employee_id": ID_NAMES,
        "status": ["status", "employment_status", "emp_status", "state"],
        "hire_date": ["hire_date", "start_date", "date_of_joining", "joined", "joining_date", "doj"],
        "termination_date": ["termination_date", "term_date", "end_date", "leave_date", "leaving_date",
                             "exit_date", "last_day", "last_working_day"],
        "cost_centre": CC_NAMES,
    },
    "payroll": {
        "employee_id": ID_NAMES,
        "cost_centre": CC_NAMES,
        "amount": ["employer_cost", "total_cost", "cost", "gross", "gross_pay", "amount", "pay", "net", "net_pay"],
    },
    "finance": {
        "cost_centre": CC_NAMES,
        "headcount": ["headcount", "head_count", "heads", "hc", "employees", "employee_count"],
        "cost": ["cost", "total_cost", "payroll_cost", "salary_cost", "staff_cost", "amount", "actual"],
    },
}
TOTAL_WORDS = {"total", "totals", "grand_total", "sum", "all"}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def money(text):
    """Parse an amount; None if empty, ValueError if unreadable."""
    if text is None:
        return None
    s = str(text).strip()
    if s == "":
        return None
    s = re.sub(r"^[^\d\-\(\.]+", "", s).replace(",", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    return -value if neg else value


def map_headers(headers, aliases, mapping):
    found = {}
    normed = {norm(h): h for h in headers}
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


def read_table(path, kind, mapping):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = map_headers(headers, ALIASES[kind], mapping)
    out = []
    for i, row in enumerate(rows, 2):
        rec = {c: (row.get(h) or "").strip() for c, h in cols.items()}
        rec["_row"] = i
        out.append(rec)
    return out, headers, cols


def rule_value(rules, key, default):
    v = rules.get(key, default)
    if isinstance(v, dict) and "value" in v:
        v = v["value"]
    return default if v is None else v


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--hr", help="HR roster CSV: one row per person")
    p.add_argument("--payroll", help="payroll register CSV for the period: one row per person paid")
    p.add_argument("--finance", help="finance cost-centre CSV: one row per cost centre, with headcount and/or cost")
    p.add_argument("--period", help="the period as YYYY-MM (a calendar month)")
    p.add_argument("--start", help="period start, YYYY-MM-DD (instead of --period)")
    p.add_argument("--end", help="period end, YYYY-MM-DD (instead of --period)")
    p.add_argument("--rules", help="rules JSON (default: references/reconcile-rules.json, an example)")
    p.add_argument("--map", action="append", default=[], metavar="FILE:CANON=HEADER",
                   help="name a column, e.g. hr:employee_id=\"Staff No\" (repeatable)")
    p.add_argument("--decimals", type=int, default=2, help="decimals amounts are rounded to (default 2)")
    p.add_argument("--tolerance", help="largest cost difference accepted as rounding (default one unit of the last decimal)")
    p.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the dates (default %%Y-%%m-%%d)")
    args = p.parse_args()

    # --- inputs ---
    if not args.hr or not args.payroll:
        print("blocked: give both --hr (the roster) and --payroll (the register); --finance is needed for cost-centre totals")
        return 2
    for label, path in (("--hr", args.hr), ("--payroll", args.payroll), ("--finance", args.finance)):
        if path and not pathlib.Path(path).is_file():
            print(f"blocked: {label} {path} does not exist or is not a file")
            return 2
    try:
        if args.period:
            y, m = (int(x) for x in args.period.split("-"))
            start = datetime.date(y, m, 1)
            end = datetime.date(y, m, calendar.monthrange(y, m)[1])
        elif args.start and args.end:
            start, end = datetime.date.fromisoformat(args.start), datetime.date.fromisoformat(args.end)
        else:
            print("blocked: no period; give --period YYYY-MM or --start and --end")
            return 2
    except ValueError:
        print(f"blocked: the period {args.period or (args.start, args.end)!r} is not YYYY-MM or YYYY-MM-DD")
        return 2
    if end < start:
        print(f"blocked: period end {end} is before its start {start}")
        return 2

    mapping = {"hr": {}, "payroll": {}, "finance": {}}
    for m in args.map:
        mm = re.match(r"^\s*(\w+)\s*:\s*(\w+)\s*=(.*)$", m)
        if not mm or mm.group(1) not in mapping or mm.group(2) not in ALIASES[mm.group(1)]:
            print(f"blocked: --map {m!r} is not FILE:CANON=HEADER; FILE is hr, payroll or finance and CANON one of "
                  + "; ".join(f"{k}: {' '.join(v)}" for k, v in ALIASES.items()))
            return 2
        mapping[mm.group(1)][mm.group(2)] = mm.group(3).strip().strip('"')

    rules_path = pathlib.Path(args.rules) if args.rules else DEFAULT_RULES
    try:
        rules = json.loads(rules_path.read_text(encoding="utf-8"))
        if not isinstance(rules, dict):
            raise ValueError("not a JSON object")
        active = {norm(s) for s in rule_value(rules, "active_statuses", [])}
        unpaid = {norm(s) for s in rule_value(rules, "unpaid_statuses", [])}
        leaver = {norm(s) for s in rule_value(rules, "terminated_statuses", [])}
        basis = str(rule_value(rules, "headcount_basis", "period_end"))
        grace = int(rule_value(rules, "final_pay_grace_days", 0))
    except (OSError, ValueError, TypeError) as exc:
        print(f"blocked: cannot read the rules file {rules_path}: {exc}")
        return 2
    if basis not in ("period_end", "any_day"):
        print(f"blocked: headcount_basis {basis!r} in {rules_path.name} is not period_end or any_day")
        return 2

    unit = Decimal(1).scaleb(-args.decimals)
    tol = Decimal(args.tolerance) if args.tolerance else unit
    q = lambda d: d.quantize(unit, rounding=ROUND_HALF_UP)

    def date(text):
        if not text:
            return None
        return datetime.datetime.strptime(text, args.date_format).date()

    tables = {}
    for kind, path in (("hr", args.hr), ("payroll", args.payroll), ("finance", args.finance)):
        if not path:
            continue
        try:
            tables[kind] = read_table(path, kind, mapping[kind])
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read {path}: {exc}")
            return 2
    for kind in tables:
        rows, headers, cols = tables[kind]
        need = ["employee_id"] if kind != "finance" else ["cost_centre"]
        missing = [c for c in need if c not in cols]
        if missing:
            print(f"{kind} columns seen: {', '.join(headers) or '(none)'}")
            print(f"blocked: no {missing[0]} column in the {kind} file; name it with --map {kind}:{missing[0]}=<header>")
            return 2
        if not [r for r in rows if any(v for k, v in r.items() if k != "_row")]:
            print(f"blocked: the {kind} file has no rows")
            return 2
    if "finance" in tables and not ({"headcount", "cost"} & set(tables["finance"][2])):
        print(f"finance columns seen: {', '.join(tables['finance'][1])}")
        print("blocked: the finance file has no headcount or cost column; name one with --map finance:headcount=<header>")
        return 2

    hr_rows, _, hr_cols = tables["hr"]
    pay_rows, _, pay_cols = tables["payroll"]
    print(f"headcount reconcile: period {start} to {end}")
    print(f"rule set: {rules.get('name', rules_path.name)} version {rules.get('version', 'not given')} "
          f"({'example file' if not args.rules else rules_path}); headcount basis {basis}, final pay grace {grace} days")
    fails, unverified, warns, info, fine = [], [], [], [], []

    # --- roster ---
    people, seen = {}, {}
    for r in hr_rows:
        eid = r.get("employee_id", "")
        if not eid:
            if any(v for k, v in r.items() if k != "_row"):
                unverified.append(f"hr row {r['_row']}: no employee id")
            continue
        seen.setdefault(eid, []).append(r["_row"])
        if eid in people:
            continue
        person = {"id": eid, "cc": r.get("cost_centre") or "", "row": r["_row"], "hire": None, "term": None,
                  "status": norm(r.get("status") or ""), "nv": False}
        for field, key in (("hire_date", "hire"), ("termination_date", "term")):
            try:
                person[key] = date(r.get(field))
            except ValueError:
                unverified.append(f"{eid}: unreadable {field.replace('_', ' ')} {r.get(field)!r} (hr row {r['_row']})")
                person["nv"] = True
        st = person["status"]
        if "status" in hr_cols:
            if not st:
                unverified.append(f"{eid}: no status on the roster (hr row {r['_row']})")
                person["nv"] = True
            elif st not in active | unpaid | leaver:
                unverified.append(f"{eid}: status {r.get('status')!r} is not in the rules file's status lists")
                person["nv"] = True
            elif st in leaver and person["term"] is None and not person["nv"]:
                unverified.append(f"{eid}: status {r.get('status')!r} but no termination date, so the period cannot be placed")
                person["nv"] = True
        if "hire_date" in hr_cols and not r.get("hire_date") and not person["nv"]:
            unverified.append(f"{eid}: no hire date on the roster")
            person["nv"] = True
        people[eid] = person
    for eid, rows in seen.items():
        if len(rows) > 1:
            fails.append(f"{eid}: on the HR roster {len(rows)} times (hr rows {', '.join(map(str, rows))})")
    if "hire_date" not in hr_cols:
        warns.append("the roster has no hire date column; everyone is taken as hired before the period")
    if "status" not in hr_cols:
        warns.append("the roster has no status column; employment is read from the dates only")

    def employed_on(pr, day):
        return (pr["hire"] is None or pr["hire"] <= day) and (pr["term"] is None or pr["term"] >= day)

    def in_period(pr):
        return (pr["hire"] is None or pr["hire"] <= end) and (pr["term"] is None or pr["term"] >= start)

    # --- register ---
    has_amount = "amount" in pay_cols
    paid, pay_seen, reg_total, reg_sum, bad_amount = {}, {}, None, Decimal(0), set()
    for r in pay_rows:
        eid = r.get("employee_id", "")
        if norm(eid) in TOTAL_WORDS or (not eid and norm(r.get("cost_centre") or "") in TOTAL_WORDS):
            try:
                reg_total = money(r.get("amount"))
            except ValueError:
                unverified.append(f"payroll TOTAL row {r['_row']}: unreadable amount {r.get('amount')!r}")
            continue
        if not eid:
            if any(v for k, v in r.items() if k != "_row"):
                unverified.append(f"payroll row {r['_row']}: no employee id")
            continue
        amt = None
        if has_amount:
            try:
                amt = money(r.get("amount"))
            except ValueError:
                unverified.append(f"{eid}: unreadable amount {r.get('amount')!r} (payroll row {r['_row']})")
                amt = None
                bad_amount.add(eid)
        pay_seen.setdefault(eid, []).append(r["_row"])
        if amt is not None:
            reg_sum += amt
        if eid in paid:
            paid[eid]["amount"] = (paid[eid]["amount"] or Decimal(0)) + (amt or Decimal(0))
            continue
        paid[eid] = {"amount": amt, "cc": r.get("cost_centre") or "", "row": r["_row"]}
    for eid, rows in pay_seen.items():
        if len(rows) > 1:
            fails.append(f"{eid}: paid {len(rows)} times in the register (payroll rows {', '.join(map(str, rows))})")
    if reg_total is not None and has_amount:
        if abs(reg_total - reg_sum) > tol:
            fails.append(f"register TOTAL row says {q(reg_total)}, the employee rows add up to {q(reg_sum)}")
        else:
            fine.append(f"register TOTAL row {q(reg_total)} ties to the employee rows")
    if not has_amount:
        warns.append("the register has no amount column; anyone listed counts as paid and costs are not checked")

    def is_paid(eid):
        pr = paid.get(eid)
        return pr is not None and (pr["amount"] is None or pr["amount"] != 0)

    # --- people on one list but not another, leavers paid ---
    expected = 0
    for eid, pr in people.items():
        st = pr["status"]
        if pr["nv"] and pr["hire"] is None and pr["term"] is None:
            continue
        got = is_paid(eid)
        amount = paid.get(eid, {}).get("amount")
        shown = f" ({q(amount)})" if amount is not None else ""
        if pr["term"] is not None and pr["term"] < start:
            if got:
                gap = (start - pr["term"]).days
                if gap <= grace:
                    warns.append(f"{eid}: terminated {pr['term']}, {gap} day(s) before the period, paid{shown}; within the final pay grace of {grace} days")
                else:
                    fails.append(f"{eid}: terminated {pr['term']}, before the period, but still paid{shown}")
            continue
        if pr["hire"] is not None and pr["hire"] > end:
            if got:
                fails.append(f"{eid}: hired {pr['hire']}, after the period, but paid{shown}")
            continue
        if pr["nv"]:
            continue
        if st in unpaid:
            if got:
                warns.append(f"{eid}: status {st} (expected unpaid) but paid{shown}")
            continue
        expected += 1
        if not got:
            why = "not in the payroll register" if eid not in paid else "in the register with an amount of 0"
            left = f", terminated {pr['term']}" if pr["term"] else ""
            fails.append(f"{eid}: on the HR roster and employed in the period{left}, but {why}")
        elif pr["term"] is not None and pr["term"] <= end:
            info.append(f"{eid}: left {pr['term']} within the period and was paid{shown} (final pay)")
    for eid in paid:
        if eid not in people and is_paid(eid):
            amount = paid[eid]["amount"]
            fails.append(f"{eid}: paid{' (' + str(q(amount)) + ')' if amount is not None else ''} but not on the HR roster")

    # --- cost centre per person ---
    if "cost_centre" in hr_cols and "cost_centre" in pay_cols:
        for eid, pr in paid.items():
            hr_cc = people.get(eid, {}).get("cc")
            if hr_cc and pr["cc"] and norm(hr_cc) != norm(pr["cc"]):
                fails.append(f"{eid}: cost centre {hr_cc} on the roster but {pr['cc']} on the register")

    # --- cost-centre totals against finance ---
    if "finance" not in tables:
        unverified.append("cost-centre totals not checked: no --finance file was given")
    else:
        fin_rows, _, fin_cols = tables["finance"]
        if "cost_centre" not in hr_cols and "headcount" in fin_cols:
            unverified.append("finance headcount not checked: the roster has no cost centre column")
        hr_count, nv_cc = {}, set()
        for eid, pr in people.items():
            if not pr["cc"]:
                continue
            if pr["nv"]:
                nv_cc.add(norm(pr["cc"]))
                continue
            counted = employed_on(pr, end) if basis == "period_end" else in_period(pr)
            if counted:
                key = norm(pr["cc"])
                hr_count[key] = hr_count.get(key, 0) + 1
        pay_cost, no_cc, nv_cost = {}, [], set()
        for eid, pr in paid.items():
            cc = pr["cc"] or people.get(eid, {}).get("cc")
            if eid in bad_amount and cc:
                nv_cost.add(norm(cc))
            if pr["amount"] is None:
                continue
            if not cc:
                no_cc.append(eid)
                continue
            pay_cost[norm(cc)] = pay_cost.get(norm(cc), Decimal(0)) + pr["amount"]
        if no_cc and "cost" in fin_cols:
            unverified.append(f"no cost centre on the register or roster for {', '.join(no_cc)}; their pay is in no cost-centre total")
        fin, names, fin_total = {}, {}, None
        for r in fin_rows:
            cc = r.get("cost_centre", "")
            try:
                hc = money(r.get("headcount")) if "headcount" in fin_cols else None
                cost = money(r.get("cost")) if "cost" in fin_cols else None
            except ValueError as exc:
                unverified.append(f"finance row {r['_row']} ({cc or 'no cost centre'}): unreadable number {exc}")
                continue
            if hc is not None and hc != hc.to_integral_value():
                unverified.append(f"finance {cc}: headcount {hc} is not a whole number (an FTE figure?), not compared")
                hc = "fte"
            if norm(cc) in TOTAL_WORDS:
                fin_total = (hc, cost, r["_row"])
                continue
            if not cc:
                if hc is not None or cost is not None:
                    unverified.append(f"finance row {r['_row']}: no cost centre")
                continue
            if norm(cc) in fin:
                fails.append(f"cost centre {cc}: listed twice in the finance file")
                continue
            fin[norm(cc)] = (hc, cost)
            names[norm(cc)] = cc
        for eid, pr in list(people.items()) + list(paid.items()):
            if pr.get("cc"):
                names.setdefault(norm(pr["cc"]), pr["cc"])
        all_cc = sorted(set(fin) | set(hr_count) | set(pay_cost))
        for key in all_cc:
            label = names.get(key, key)
            hc, cost = fin.get(key, (None, None))
            in_fin = key in fin
            if "headcount" in fin_cols and key in nv_cc:
                unverified.append(f"cost centre {label}: headcount not compared, a person in it could not be placed in the period")
            elif "headcount" in fin_cols and "cost_centre" in hr_cols and hc != "fte":
                want = hr_count.get(key, 0)
                stated = int(hc) if hc is not None else 0
                if not in_fin and want:
                    fails.append(f"cost centre {label}: {want} on the HR roster, not in the finance file")
                elif hc is None and in_fin and want:
                    fails.append(f"cost centre {label}: finance headcount blank, HR roster has {want}")
                elif stated != want:
                    fails.append(f"cost centre {label}: finance headcount {stated}, HR roster has {want} ({basis.replace('_', ' ')})")
                else:
                    fine.append(f"cost centre {label}: headcount {want} agrees")
            if "cost" in fin_cols and key in nv_cost:
                unverified.append(f"cost centre {label}: cost not compared, an amount in it could not be read")
            elif "cost" in fin_cols and has_amount:
                got = pay_cost.get(key, Decimal(0))
                if not in_fin and got:
                    fails.append(f"cost centre {label}: register pays {q(got)}, not in the finance file")
                elif cost is None and in_fin and got:
                    fails.append(f"cost centre {label}: finance cost blank, register pays {q(got)}")
                elif cost is not None and abs(cost - got) > tol:
                    fails.append(f"cost centre {label}: finance cost {q(cost)}, register pays {q(got)} (off by {q(abs(cost - got))})")
                elif cost is not None:
                    fine.append(f"cost centre {label}: cost {q(got)} agrees")
            elif "cost" in fin_cols and not has_amount:
                unverified.append(f"cost centre {label}: finance cost not compared, the register has no amount column")
        if fin_total is not None:
            t_hc, t_cost, row = fin_total
            if t_hc not in (None, "fte"):
                s = sum(int(v[0]) for v in fin.values() if v[0] not in (None, "fte"))
                if int(t_hc) != s:
                    fails.append(f"finance TOTAL row headcount {int(t_hc)}, its cost-centre rows add up to {s}")
            if t_cost is not None:
                s = sum((v[1] for v in fin.values() if v[1] is not None), Decimal(0))
                if abs(t_cost - s) > tol:
                    fails.append(f"finance TOTAL row cost {q(t_cost)}, its cost-centre rows add up to {q(s)}")

    print(f"roster: {len(people)} people, {expected} expected in the register; register: {len(paid)} people paid")
    for x in fine:
        print(f"  ok   {x}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: checked against the rule set above only; not employment, tax or accounting advice")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; the reconciliation is not a pass")
        return 2
    print(f"RESULT pass: {len(people)} people on the roster, {len(paid)} paid, cost-centre totals agree")
    return 0


if __name__ == "__main__":
    sys.exit(main())
