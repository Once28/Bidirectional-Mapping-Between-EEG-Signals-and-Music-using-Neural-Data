#!/usr/bin/env python3
"""Check payroll maths per employee against the user's own rule file, and tie the totals to the register. Read-only.

  payroll_check.py register.csv --rules rules.json
  payroll_check.py register.csv --rules rules.json --totals summary.json
  payroll_check.py register.csv --rules rules.json --map employee_id="Staff No" --map gross="Gross Pay"

The register is a CSV with one row per employee for one pay period. A row whose employee id is TOTAL
(or TOTALS, GRAND TOTAL) is the register's totals line; it is not an employee.

What it checks, per employee:
  gross       hourly: rate x hours + overtime hours x rate x overtime_multiplier (+ other pay)
              salary: salary per period, or annual salary / salary_periods_per_year (+ other pay)
              against the stated gross
  deductions  each deduction in the rules file, worked out and compared with its column:
                percent  percent of a base (gross, or gross less named deductions), the base capped at
                         base_cap if given, the amount capped at cap if given
                fixed    a fixed amount
              a rule may name the employees it applies to; otherwise it applies to everyone
  total       the stated total deductions = the sum of the deduction columns
  net         net = gross - total deductions; a negative net fails
  ids         every row has an employee id and no id appears twice
And for the register:
  totals      the sum of gross, of each deduction, of total deductions and of net over the employees
              = the TOTAL row and/or the --totals file; the employee count too if the totals give one

Rules file (JSON), all amounts as strings or numbers:
  {"name": "Example rules", "version": "2026-12",
   "overtime_multiplier": "1.5",                     (or {"value": "1.5", ...})
   "salary_periods_per_year": 12,                     (leave out when the salary column is per period)
   "deductions": {
     "pension": {"type": "percent", "percent": "5", "cap": "250"},
     "tax":     {"type": "percent", "percent": "10", "less": ["pension"], "base_cap": "8000"},
     "health":  {"type": "fixed", "amount": "40", "employees": ["E001", "E002"]},
     "union":   {"type": "fixed", "amount": "12", "column": "Union dues"}}}
A deduction's column is its name unless "column" says otherwise. An empty cell counts as 0.

Totals file (JSON): {"gross": "...", "total_deductions": "...", "net": "...", "employees": 5, "pension": "..."}.

It checks arithmetic against the rules you give. It does not know any country's tax tables, thresholds or
which deductions are legally due. Not tax, legal or employment advice; a qualified payroll person signs off.

Canonical columns (found by common names, or named with --map canonical=header, repeatable):
employee_id name pay_type rate hours overtime_hours salary other_pay gross total_deductions net.

Exit codes: 0 = pass, 1 = fail (wrong gross, deduction, total or net, negative net, duplicate or missing id,
            totals that do not tie), 2 = not verified (a figure it could not work out, no rules, no totals to
            tie to) or blocked (no register, no rows, unreadable rules, columns it cannot map).
            The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ALIASES = {
    "employee_id": ["employee_id", "emp_id", "employee_no", "employee_number", "staff_id", "id", "employee"],
    "name": ["name", "employee_name", "full_name"],
    "pay_type": ["pay_type", "type", "basis", "pay_basis"],
    "rate": ["rate", "hourly_rate", "pay_rate", "rate_per_hour"],
    "hours": ["hours", "regular_hours", "hours_worked", "normal_hours"],
    "overtime_hours": ["overtime_hours", "ot_hours", "overtime"],
    "salary": ["salary", "period_salary", "annual_salary", "base_salary", "basic"],
    "other_pay": ["other_pay", "bonus", "allowance", "allowances", "other_earnings"],
    "gross": ["gross", "gross_pay", "total_gross", "gross_earnings"],
    "total_deductions": ["total_deductions", "deductions", "deductions_total"],
    "net": ["net", "net_pay", "take_home", "net_salary"],
}
TOTAL_IDS = {"total", "totals", "grand_total"}
HOURLY = {"hourly", "hour", "hours", "h", "wage", "wages"}
SALARY = {"salary", "salaried", "s", "monthly", "annual"}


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


def plain(val):
    """A rules value may be bare or {"value": ...}."""
    if isinstance(val, dict):
        return val.get("value")
    return val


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


def load_rules(path):
    """Return (label, overtime multiplier or None, periods or None, list of rule dicts). Raises ValueError."""
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("the rules file is not a JSON object")
    label = " ".join(str(data[k]) for k in ("name", "version") if data.get(k)) or pathlib.Path(path).name
    ot = plain(data.get("overtime_multiplier"))
    ot = money(ot) if ot not in (None, "") else None
    periods = plain(data.get("salary_periods_per_year"))
    periods = money(periods) if periods not in (None, "") else None
    if periods is not None and periods <= 0:
        raise ValueError("salary_periods_per_year must be above 0")
    table = data.get("deductions", {})
    if not isinstance(table, dict):
        raise ValueError("'deductions' is not an object of name -> rule")
    rules = []
    for name, r in table.items():
        if not isinstance(r, dict):
            raise ValueError(f"deduction {name!r} is not an object")
        kind = str(r.get("type", "")).strip().lower()
        rule = {"name": name, "type": kind, "column": r.get("column") or name,
                "employees": {str(e).strip() for e in r["employees"]} if r.get("employees") else None,
                "less": list(r.get("less") or [])}
        if kind == "percent":
            if r.get("percent") in (None, ""):
                raise ValueError(f"deduction {name!r} is percent but has no 'percent'")
            rule["percent"] = money(str(plain(r["percent"])).rstrip("%"))
            rule["cap"] = money(plain(r.get("cap"))) if plain(r.get("cap")) not in (None, "") else None
            rule["base_cap"] = money(plain(r.get("base_cap"))) if plain(r.get("base_cap")) not in (None, "") else None
        elif kind == "fixed":
            if r.get("amount") in (None, ""):
                raise ValueError(f"deduction {name!r} is fixed but has no 'amount'")
            rule["amount"] = money(plain(r["amount"]))
        else:
            raise ValueError(f"deduction {name!r} has type {kind or '(none)'!r}; use percent or fixed")
        rules.append(rule)
    names = {r["name"] for r in rules}
    for r in rules:
        for other in r["less"]:
            if other not in names:
                raise ValueError(f"deduction {r['name']!r} subtracts {other!r}, which is not in the rules")
    return label, ot, periods, rules


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("register", help="CSV payroll register, one row per employee for one period")
    p.add_argument("--rules", help="JSON rules file: deductions, overtime multiplier, salary periods")
    p.add_argument("--totals", help="JSON file of register totals to tie to (gross, total_deductions, net, ...)")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--decimals", type=int, default=2, help="decimals amounts are rounded to (default 2)")
    p.add_argument("--tolerance", help="largest difference accepted as rounding (default one unit of the last decimal)")
    args = p.parse_args()

    src = pathlib.Path(args.register)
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
    unit = Decimal(1).scaleb(-args.decimals)
    try:
        tol = Decimal(args.tolerance) if args.tolerance else unit
    except InvalidOperation:
        print(f"blocked: --tolerance {args.tolerance!r} is not a number")
        return 2
    q = lambda d: d.quantize(unit, rounding=ROUND_HALF_UP)

    label, ot_mult, periods, rules = "none", None, None, []
    if args.rules:
        try:
            label, ot_mult, periods, rules = load_rules(args.rules)
        except (OSError, ValueError, TypeError) as exc:
            print(f"blocked: cannot use the rules file {args.rules}: {exc}")
            return 2
    ext_totals = None
    if args.totals:
        try:
            ext_totals = json.loads(pathlib.Path(args.totals).read_text(encoding="utf-8"))
            if not isinstance(ext_totals, dict):
                raise ValueError("not a JSON object")
        except (OSError, ValueError) as exc:
            print(f"blocked: cannot read the totals file {args.totals}: {exc}")
            return 2

    try:
        with open(src, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    cols = map_headers(headers, mapping)
    if "employee_id" not in cols:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print("blocked: no employee id column found; name it with --map employee_id=<header>")
        return 2
    normed = {norm(h): h for h in headers}
    ded_cols = {}
    for r in rules:
        c = r["column"]
        ded_cols[r["name"]] = c if c in headers else normed.get(norm(c))

    get = lambda row, c: (row.get(cols[c]) or "").strip() if c in cols else ""
    employees, total_rows = [], []
    for i, row in enumerate(rows, 2):
        if not any((v or "").strip() for v in row.values()):
            continue
        if norm(get(row, "employee_id")) in TOTAL_IDS:
            total_rows.append((i, row))
        else:
            employees.append((i, row))
    if not employees:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no employee rows found in {src}")
        return 2

    print(f"payroll check: {len(employees)} employee rows from {src}")
    print(f"rules: {label if args.rules else 'none given'}; rounding: {args.decimals} decimals, tolerance {tol}")
    fails, unverified, info = [], [], []
    if not args.rules:
        unverified.append("no --rules file, so no deduction was checked against a rule")
    for r in rules:
        if ded_cols[r["name"]] is None:
            unverified.append(f"deduction '{r['name']}': no column '{r['column']}' in the register, so it is not checked")

    seen, clean = {}, 0
    sums = {k: Decimal(0) for k in ("gross", "total_deductions", "net")}
    ded_sums = {r["name"]: Decimal(0) for r in rules}
    sums_ok = True
    for i, row in employees:
        eid = get(row, "employee_id")
        tag = eid or f"row {i}"
        bad, nv = [], []
        if not eid:
            bad.append(f"row {i} has no employee id")
        elif eid in seen:
            bad.append(f"duplicate employee id, also on row {seen[eid]}")
        else:
            seen[eid] = i
        try:
            vals = {c: money(get(row, c)) for c in ("rate", "hours", "overtime_hours", "salary", "other_pay",
                                                     "gross", "total_deductions", "net")}
        except ValueError as exc:
            unverified.append(f"{tag}: unreadable amount {exc}")
            sums_ok = False
            continue
        # gross
        ptype = norm(get(row, "pay_type"))
        if ptype not in HOURLY | SALARY:
            if ptype:
                ptype = "?"
            elif vals["rate"] is not None and vals["hours"] is not None:
                ptype = "hourly"
            elif vals["salary"] is not None:
                ptype = "salary"
        computed = None
        other = vals["other_pay"] or Decimal(0)
        if ptype in HOURLY:
            if vals["rate"] is None or vals["hours"] is None:
                nv.append("hourly but rate or hours missing, so gross is not checked")
            elif vals["overtime_hours"] and ot_mult is None:
                nv.append("overtime hours but no overtime_multiplier in the rules, so gross is not checked")
            else:
                ot = (vals["overtime_hours"] or 0) * vals["rate"] * (ot_mult or 0)
                computed = q(vals["rate"] * vals["hours"] + ot + other)
                how = f"{vals['rate']} x {vals['hours']} h" + (f" + {vals['overtime_hours']} OT h x {ot_mult}"
                                                                 if vals["overtime_hours"] else "")
        elif ptype in SALARY:
            if vals["salary"] is None:
                nv.append("salaried but no salary, so gross is not checked")
            else:
                computed = q((vals["salary"] / periods if periods else vals["salary"]) + other)
                how = f"salary {vals['salary']}" + (f" / {periods} periods" if periods else "")
        else:
            nv.append(f"pay type {get(row, 'pay_type') or '(none)'} not known and no rate x hours or salary, "
                      "so gross is not checked")
        if other and computed is not None:
            how += f" + other pay {other}"
        gross = vals["gross"]
        if computed is not None:
            if gross is None:
                info.append(f"{tag}: no gross stated; worked out as {computed}")
                gross = computed
            elif abs(gross - computed) > tol:
                bad.append(f"gross says {gross}, but {how} = {computed} (off by {q(abs(gross - computed))})")
            elif gross != computed:
                info.append(f"{tag}: gross {gross} vs {computed}, a rounding difference within {tol}")
        if gross is None:
            nv.append("no gross stated and none could be worked out; deductions and net not checked")
            for x in bad:
                fails.append(f"{tag}: {x}")
            for x in nv:
                unverified.append(f"{tag}: {x}")
            sums_ok = False
            continue
        # deductions
        stated_ded, expected_ded = {}, {}
        for r in rules:
            col = ded_cols[r["name"]]
            if col is None:
                continue
            try:
                stated_ded[r["name"]] = money(row.get(col)) or Decimal(0)
            except ValueError as exc:
                nv.append(f"unreadable {r['name']} {exc}")
                sums_ok = False
        for r in rules:
            name = r["name"]
            if name not in stated_ded:
                continue
            missing = [o for o in r["less"] if o not in stated_ded]
            if missing and (r["employees"] is None or eid in r["employees"]) and r["type"] == "percent":
                nv.append(f"{name} not checked, since {', '.join(missing)} could not be read")
                ded_sums[name] += stated_ded[name]
                continue
            applies = r["employees"] is None or eid in r["employees"]
            if not applies:
                expect = Decimal(0)
            elif r["type"] == "fixed":
                expect = q(r["amount"])
            else:
                base = gross - sum((stated_ded.get(o, Decimal(0)) for o in r["less"]), Decimal(0))
                if r["base_cap"] is not None and base > r["base_cap"]:
                    base = r["base_cap"]
                expect = q(max(base, Decimal(0)) * r["percent"] / Decimal(100))
                if r["cap"] is not None and expect > r["cap"]:
                    expect = q(r["cap"])
            expected_ded[name] = expect
            got = stated_ded[name]
            if abs(got - expect) > tol:
                if not applies:
                    why = "the rule does not apply to this employee"
                elif r["type"] == "fixed":
                    why = f"the rule is a fixed {q(r['amount'])}"
                else:
                    why = (f"{r['percent']}% of " + ("gross" + "".join(f" less {o}" for o in r["less"]))
                           + (f", base capped at {r['base_cap']}" if r["base_cap"] is not None else "")
                           + (f", capped at {r['cap']}" if r["cap"] is not None else "") + f" gives {expect}")
                bad.append(f"{name} says {got}, but {why} (off by {q(abs(got - expect))})")
            elif got != expect:
                info.append(f"{tag}: {name} {got} vs {expect}, a rounding difference within {tol}")
            ded_sums[name] += got
        # total deductions and net
        col_sum = sum(stated_ded.values(), Decimal(0))
        all_cols = args.rules and all(ded_cols[r["name"]] for r in rules) and len(stated_ded) == len(rules)
        tded = vals["total_deductions"]
        if tded is not None and all_cols and abs(tded - col_sum) > tol:
            bad.append(f"total deductions says {tded}, the deduction columns add up to {q(col_sum)}")
        if tded is None:
            if all_cols:
                tded = col_sum
            else:
                nv.append("no total deductions column and not every deduction has a column, so net is not checked")
        net = vals["net"]
        if net is None:
            nv.append("no net stated")
        elif tded is not None:
            expect = q(gross - tded)
            if abs(net - expect) > tol:
                bad.append(f"net says {net}, but gross {q(gross)} - deductions {q(tded)} = {expect}"
                           f" (off by {q(abs(net - expect))})")
            if net < 0:
                bad.append(f"net pay is negative ({net})")
        if net is None or tded is None:
            sums_ok = False
        else:
            sums["net"] += net
            sums["total_deductions"] += tded
        sums["gross"] += gross
        for x in bad:
            fails.append(f"{tag}: {x}")
        for x in nv:
            unverified.append(f"{tag}: {x}")
        if not bad and not nv:
            clean += 1

    # totals
    targets = []
    for i, row in total_rows:
        t = {c: get(row, c) for c in ("gross", "total_deductions", "net")}
        for r in rules:
            if ded_cols.get(r["name"]):
                t[r["name"]] = (row.get(ded_cols[r["name"]]) or "").strip()
        targets.append((f"TOTAL row {i}", t))
    if len(total_rows) > 1:
        fails.append(f"register: {len(total_rows)} TOTAL rows; there should be one")
    if ext_totals is not None:
        targets.append((f"totals file {pathlib.Path(args.totals).name}", ext_totals))
    computed_totals = dict(sums) | {n: v for n, v in ded_sums.items() if ded_cols.get(n)}
    if not targets:
        unverified.append("register: no TOTAL row and no --totals file, so the totals are not tied; "
                          f"the rows add up to gross {q(sums['gross'])}, deductions {q(sums['total_deductions'])},"
                          f" net {q(sums['net'])}")
    for where, t in targets:
        tied = []
        for key, value in t.items():
            if key == "employees":
                try:
                    n = int(str(value).strip())
                except ValueError:
                    unverified.append(f"{where}: unreadable employee count {value!r}")
                    continue
                if n != len(employees):
                    fails.append(f"{where}: says {n} employees, the register has {len(employees)} employee rows")
                continue
            if key not in computed_totals or value in (None, ""):
                continue
            try:
                stated = money(value)
            except ValueError:
                unverified.append(f"{where}: unreadable {key} {value!r}")
                continue
            if not sums_ok:
                unverified.append(f"{where}: {key} not tied, since some rows could not be read")
                continue
            got = q(computed_totals[key])
            if abs(stated - got) > tol:
                fails.append(f"{where}: {key} says {stated}, the employee rows add up to {got}"
                             f" (off by {q(abs(stated - got))})")
            else:
                tied.append(key)
        if tied:
            info.append(f"{where}: ties on {', '.join(tied)}")

    print(f"checked and fine: {clean} of {len(employees)} employees")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: checked against the rules file given only; whether a rate, cap or deduction is legally right "
          "is not checked. Not tax advice.")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; this is not a pass")
        return 2
    print(f"RESULT pass: {len(employees)} employees, gross, deductions, net and totals check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
