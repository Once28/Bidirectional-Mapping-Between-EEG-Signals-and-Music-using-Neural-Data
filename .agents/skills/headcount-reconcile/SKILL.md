---
name: headcount-reconcile
description: Reconciles a period's HR roster, payroll register and finance cost centres: people on one list but not another, leavers still paid, cost-centre heads or cost that differ. Use when someone asks "does HR match payroll this month", "is anyone being paid who left", "why doesn't finance's headcount agree with ours", or before a month-end close. Not for the pay maths per employee (use payroll-check) or leave balances (use leave-balance-check).
license: MIT
metadata:
  pack: payroll
  version: 0.7.0
  needs: python3
---

# Headcount reconcile

Produces, for one period, every person on the HR roster but not paid, every person paid but not on the roster, every leaver or future starter who was paid, every cost centre that differs between roster and register, and every cost centre whose finance headcount or cost does not agree.

## Done when

- `scripts/headcount_reconcile.py` ran on the roster, the register and the finance file for the period, and its RESULT line is reported as it printed it.
- Each failure is named with the employee id or cost centre and both figures.
- People or cost centres the script could not place (an unknown status, an unreadable date or amount, no finance file) are listed as not verified, not counted as fine.
- The reply names the rule set and version used (printed on the `rule set:` line) and the headcount basis.

End in exactly one state: **pass** (every list agrees for the period), **fail** (someone on one list but not another, a leaver or future starter paid, a duplicate id, a cost centre that differs, a headcount, cost or TOTAL row that does not tie), **not verified** (name what could not be checked), or **blocked** (a file or the period is missing, a rules file cannot be read, or columns the script cannot map).

This compares the user's own files with each other, using the status words, headcount basis and grace days in the rules file it names. It does not check employment law, an accounting standard or whether a leaver's final pay is right. It is not legal, tax or employment advice; a qualified payroll or HR person signs off before anyone's pay is stopped or changed.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| HR roster | CSV, one row per person: id, status, hire and termination dates, cost centre | ask for the export; end as blocked |
| Payroll register | CSV for the same period: id, cost centre, amount paid (a TOTAL row is checked if present) | ask for the export; end as blocked |
| Finance cost centres | CSV: cost centre, headcount and/or cost | without it the totals are not verified; ask for it |
| The period | a month (`--period 2026-11`) or `--start` and `--end` | ask; end as blocked |

A spreadsheet (.xlsx) is not read directly: export each sheet to CSV first, or run `sheet-audit` first if it is installed. Names are not needed; ids are enough, and the reply quotes ids, not names.

## Steps

The script is `scripts/headcount_reconcile.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/headcount_reconcile.py"`.

1. **Check needs.** Find the three files and the period. Read only their header rows; do not open every row by hand.
2. **Pick the rules.** Without `--rules` the script uses `references/reconcile-rules.json`, an example: its status words, `headcount_basis` (`period_end` or `any_day`) and `final_pay_grace_days` are mstack defaults. If the user's HR export uses other status words, or finance counts heads another way, ask for their values and pass a copy with `--rules`. Do not invent a policy.
3. **Run the check.**
   ```
   python3 scripts/headcount_reconcile.py --hr roster.csv --payroll register.csv --finance cost-centres.csv --period 2026-11 [--rules rules.json]
   ```
   - `--decimals` and `--tolerance` set the rounding on costs; the default accepts one cent and no more.
4. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map hr:employee_id="Person Ref" --map finance:headcount="Heads"`, and run again. Say which mapping was used.
5. **Report.** End state first. Then each FAIL with the id or cost centre and both figures, the NOT VERIFIED items, warnings (final pay within the grace days, someone on unpaid leave who was paid), and the rule set, version and headcount basis. Close with the sign-off line above.

## Rules

- Report the script's lists and figures. Do not match people by eye or fix a count in the reply.
- Never edit the roster, register or finance file. Corrections go through the user's own HR, payroll and ledger systems.
- A leaver paid after leaving is a finding even if the user expects a recovery; say so and let them record it.
- A status the rules file does not list stays not verified. Do not guess whether "contractor" or "secondment" counts.
- A register row of 0 counts as not paid. Someone who left within the period and got a final payment is information, not a failure.
- Keep pay details on the machine; quote ids, not names.

## Not for

- Whether each person's gross, deductions and net are right → use `payroll-check`.
- Leave accruals, carry-over and negative balances → use `leave-balance-check`.
- Comparing any two exports row by row → use `data-diff`.
- Bank or ledger account reconciliation → a finance close process.
- Whether someone should have been terminated, or their final pay entitlement: that is for an HR or employment professional.

## Level

- beginner: explain what headcount basis means (end of period vs any day), why a leaver can still get a final payment, and what a cost centre is.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
