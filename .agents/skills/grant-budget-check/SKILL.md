---
name: grant-budget-check
description: Checks grant spend against its budget: over-spend past the allowed variance per line and period, spend outside the grant dates, restricted funds used off-budget, indirect rate over the cap. Use when asked "are we over budget on the grant", "check our grant spending before the funder report", or before a grant report or audit. Not for matching donations to bank deposits (use donation-reconcile), months of cash left (use runway) or rules on any CSV (use data-check).
license: MIT
metadata:
  pack: nonprofit
  version: 0.7.0
  needs: python3
---

# Grant budget check

Produces, for each grant, the budget lines and periods spent past the allowed variance, the expenses dated outside the grant period, the spend on lines the budget does not have, and the indirect cost rate against its cap.

## Done when

- `scripts/grant_budget_check.py` ran on the user's budget, spend and terms files, and its RESULT line is reported as it printed it.
- Each failure is named with its grant, line (and period or spend row) and the figures the script printed.
- Grants or rows the script could not check (no terms, no cap, an unreadable amount or date) are listed as not verified, not counted as fine.
- The reply says which allowed variance and which indirect cap were used, and where each came from.

End in exactly one state: **pass** (every line within budget and variance, every expense inside the period, no off-budget spend on a restricted grant, indirect rate at or under the cap), **fail** (any of those broken), **not verified** (name the grants and what could not be checked), or **blocked** (a file missing or empty, or columns the script cannot map).

This is arithmetic on the user's own budget against the terms they give. It checks against the grant agreement as the user transcribed it, not against a funder's rulebook. Where a US federal award is involved, the indirect cost and allowability rules are in 2 CFR 200 (the Uniform Guidance, 2024 revision); the script does not apply them and does not decide whether a cost is allowable. It is not accounting, audit or legal advice; a qualified person (the grants accountant or auditor) signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The budget | a CSV with grant, line, amount, and optionally period (YYYY, YYYY-MM, YYYY-Qn) and variance_pct | ask for an export of the approved budget; end as blocked |
| The spend | a CSV with date, grant, line, amount, from the ledger or the grant's fund report | ask for the export; end as blocked |
| The grant terms | a CSV with grant, start, end, indirect_cap_pct, variance_pct, restricted | without it, the period and the cap are not verified; ask for the award dates and cap |

A spreadsheet (.xlsx) is not read directly: export each sheet to CSV, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/grant_budget_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/grant_budget_check.py"`.

1. **Check needs.** Find the three files. Read only their header rows; do not add up spend by hand.
2. **Run the check.**
   ```
   python3 scripts/grant_budget_check.py budget.csv actuals.csv --terms terms.csv [--variance 10] [--base-exclude Equipment]
   ```
   - The allowed variance comes from the budget row, then the terms row, then `--variance`, then `references/grant-rules.json` (0%, so any over-spend fails). Use only a figure the user or the award letter gives.
   - The indirect base is direct spend on budgeted lines. Lines the funder leaves out of the base (equipment, subawards over a limit) go in `--base-exclude` or the terms' `base_exclude` column, separated by `;`.
   - Indirect lines are found by a `type` column of `indirect` or by the words in `references/grant-rules.json`. The 15% figure there is an example only and is never applied.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map line="Budget category" --map amount="Approved USD"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with grant, line and figures, the NOT VERIFIED items, the warnings (off-budget spend on an unrestricted grant, duplicate budget rows) and the over-spends that stayed within variance.

## Rules

- Report the script's numbers. Do not recompute a line or the indirect rate by eye, or move spend between lines in the reply.
- Never edit the budget, the spend or the terms. Re-coding an expense or rebudgeting is the user's job, often with the funder's written approval.
- Spend outside the period still counts in the line totals; say so when it changes a line's result.
- A grant missing from the terms stays not verified. Do not guess its dates or cap.
- When the terms do not say whether a grant is restricted, the script treats it as restricted. Say so; the user can mark it `no`.

## Not for

- Matching gifts between the donor database, the processor and the bank → use `donation-reconcile`.
- Months of cash left or burn rate → use `runway`.
- Plain rules on any CSV (not null, unique, ranges) → use `data-check`.
- Broken formulas in the budget workbook → use `sheet-audit`.
- Writing the funder report or deciding whether a cost is allowable.

## Level

- beginner: explain allowed variance, restricted funds and the indirect cost base in one line each.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
