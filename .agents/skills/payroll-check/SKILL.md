---
name: payroll-check
description: Checks a payroll register per employee: gross from rate and hours or salary, each deduction against the user's rule file, net as gross minus deductions, and totals that tie. Use when someone asks "check this payroll before it's paid", "is the net pay right", "do the pay run totals add up", or a payroll export needs checking. Arithmetic only, not tax advice. Not for leave balances (use leave-balance-check) or people missing between HR, payroll and finance lists (use headcount-reconcile).
license: MIT
metadata:
  pack: payroll
  version: 0.7.0
  needs: python3
---

# Payroll check

Produces, for one pay period's register, every employee whose gross, deductions, total deductions or net pay does not follow from their rate, hours, salary and the user's own rules, and every register total that does not tie to the employee rows.

## Done when

- `scripts/payroll_check.py` ran on the register with the user's rules file, and its RESULT line is reported as it printed it.
- Each failure is named with the employee id, the figure stated and the figure expected.
- Employees or figures the script could not work out (no rules, no rate, no totals row) are listed as not verified, not counted as fine.
- The reply names the rule set and version the check used (the `name` and `version` in the rules file) and says the rules themselves were not checked.

End in exactly one state: **pass** (gross, every deduction, net and the totals check out), **fail** (a wrong gross, deduction, total or net, a negative net, a duplicate or missing employee id, totals that do not tie), **not verified** (name the employees and what could not be checked), or **blocked** (no register, no rows, an unreadable rules file, or columns the script cannot map).

This is arithmetic on the user's register against the rules the user gives. It checks against the rule set and version named in that file, not against any country's tax tables or employment law, and it does not say whether a deduction is legally due or a rate is right. It is not tax, legal or employment advice; a qualified payroll person or accountant signs off before anyone is paid.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The register | a CSV with one row per employee for one period; a TOTAL row if the register has one | ask for the export; end as blocked |
| A rules file | JSON with each deduction as percent (with optional cap and base cap) or fixed, and the overtime multiplier | without it every deduction is not verified; ask for it |

A spreadsheet (.xlsx) is not read directly: export the register sheet to CSV first, or run `sheet-audit` first if it is installed. Employee names are not needed; ids are enough, and the reply quotes ids, not names.

## Steps

The script is `scripts/payroll_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/payroll_check.py"`.

1. **Check needs.** Find the register and the rules file. Read the register's header row only; do not open every row by hand.
2. **Write no rules from memory.** If the user has no rules file, `references/example-rules.json` shows the format. Its rates, caps and amounts are made up. Ask the user for theirs; do not fill in a country's rates.
3. **Run the check.**
   ```
   python3 scripts/payroll_check.py <register.csv> --rules <rules.json> [--totals summary.json]
   ```
   - `--totals` ties the rows to a separate summary (a bank file total, a ledger journal) as well as to the TOTAL row.
   - `--decimals` and `--tolerance` set the rounding; the default accepts one cent of rounding and lists it.
4. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map employee_id="Staff No" --map gross="Gross Pay"`, and run again. A deduction's column is its name in the rules, or the rule's `column`. Say which mapping was used.
5. **Report.** End state first. Then each FAIL with the employee id and the expected figure, the NOT VERIFIED items, and the rule set and version used. Close with the sign-off line above.

## Rules

- Report the script's figures. Do not recompute pay by eye or correct a figure in the reply.
- Never edit the register or the rules. Corrections go through the user's payroll system.
- A deduction with no rule stays not verified. Do not guess a tax rate, threshold or cap.
- A totals row that ties while a row is wrong is still a fail: the totals only prove the sums, not the rows.
- Keep pay details out of anything that leaves the machine; quote employee ids, not names, in the reply.

## Not for

- Leave balances, accruals and carry-over → use `leave-balance-check`.
- People on one list but not another, or terminated staff still paid → use `headcount-reconcile`.
- Invoice numbering, tax and totals → use `invoice-check`.
- Plain data rules on any CSV (unique ids, no blanks) → use `data-check`.
- Which deductions or tax rates apply by law: that is a question for a payroll professional.

## Level

- beginner: explain gross, deductions and net, why a cap stops a percent deduction growing, and what tying totals means.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
