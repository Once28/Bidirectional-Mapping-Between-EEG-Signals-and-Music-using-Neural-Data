---
name: leave-balance-check
description: Checks that leave balances in a CSV roll forward (opening + accrual - taken + adjustments = closing) and meet the accrual, carry-over cap and negative-balance rules in a leave policy file. Use when someone asks "do these leave balances add up", "why is her holiday balance wrong", or before a year-end carry-over or leave report goes out. Not for gross-to-net pay maths (use payroll-check) or matching the HR roster to payroll (use headcount-reconcile).
license: MIT
metadata:
  pack: payroll
  version: 0.7.0
  needs: python3
---

# Leave balance check

Produces, for a leave balance export, every row that does not roll forward, every opening that does not follow the previous closing, and every accrual, carry-over, maximum or negative balance that breaks the user's leave policy file.

## Done when

- `scripts/leave_balance_check.py` ran on the whole export the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with the employee id, leave type, period and the expected value.
- Rows, leave types or rules the script could not check (no policy file, a leave type missing from it, an unreadable number) are listed as not verified, not counted as fine.
- The reply names the policy file and the version the script printed, and says the balances were checked against that file only.

End in exactly one state: **pass** (every row rolls forward and meets the policy), **fail** (a row that does not add up, a break in continuity, a duplicate row, an accrual, carry-over cap, maximum or negative limit broken), **not verified** (name what could not be checked and why), or **blocked** (no file, no rows, columns the script cannot map, a policy file it cannot read).

This is arithmetic on the user's own balances against the rules in their own policy file, at the version that file states. It does not check the statutory minimum leave of any country or whether the policy itself is lawful. It is not employment or legal advice; a qualified HR or payroll person signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Leave balances | a CSV with employee, leave type, opening, accrual, taken and closing (period, adjustment, fte and reason if there) | ask for an export from the HR or payroll system; end as blocked |
| Leave policy | a JSON policy file with the rules per leave type | without it the arithmetic still runs, the policy rules are not verified; ask for the policy |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/leave_balance_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/leave_balance_check.py"`.

1. **Check needs.** Find the balance file and the policy. Read the header row only; do not add up balances by hand.
2. **Write the policy file if the user gave the rules in words.** Copy the shape of `references/leave-policy.json` into a new file in the user's project (never over an existing one) and fill in only the rules the user stated, with their policy name and version. The rules in the reference file are made up; do not use them as the user's policy. Show the user the file before running.
3. **Run the check.**
   ```
   python3 scripts/leave_balance_check.py <balances.csv> --policy <policy.json> [--tolerance 0.01] [--decimals 2]
   ```
   - Hours instead of days work the same way; the rules in the policy are in the same unit as the CSV.
   - `--tolerance` sets the largest difference accepted as rounding; the default is one unit of the last decimal, and accepted rounding is listed.
4. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map employee="Staff #" --map closing="Balance c/f"`, and run again. Say which mapping was used.
5. **Report.** End state first. Then each FAIL with employee, leave type, period and expected value, the NOT VERIFIED items, and warnings (adjustments with no reason, missing periods, amounts above the cap that were dropped at year start).

## Rules

- Report the script's numbers. Do not recompute balances by eye or correct a figure in the reply.
- Never edit the balance export or the policy. Corrections are made by the user in their HR or payroll system.
- A leave type or rule missing from the policy stays not verified. Do not fill in a country's statutory figure from memory.
- An opening that does not follow the previous closing is a finding even when the user says it was a manual fix: it needs an adjustment row with a reason.
- Name employees by the id in the file. Do not copy names, notes or other personal details into the reply beyond what the findings need.

## Not for

- Gross pay, deductions and net pay → use `payroll-check`.
- People on the HR roster but not on payroll, or cost-centre totals → use `headcount-reconcile`.
- Plain rules on any CSV (unique, not null, ranges) → use `data-check`.
- What changed between two exports → use `data-diff`.
- Advice on what a leave policy should say, or what the law requires.

## Level

- beginner: explain roll forward, carry-over caps and why an opening has to match the last closing.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
