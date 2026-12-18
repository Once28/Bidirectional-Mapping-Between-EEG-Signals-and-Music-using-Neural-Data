---
name: report-tie-out
description: Ties every line of a financial report (CSV or Markdown table) back to the trial balance or ledger through an account mapping, and checks that subtotals foot and rows cross-foot. Use when someone asks "does this P&L tie to the TB", "do the totals in this report add up", "check the board pack numbers against the ledger" or before a report goes out. Not for debits equal credits in the ledger itself (use ledger-balance) or matching bank lines to the books (use reconcile).
license: MIT
metadata:
  pack: finance
  version: 0.7.0
  needs: python3
---

# Report tie-out

Produces, for one report, every line that does not equal its accounts in the source, every subtotal that does not foot, every row that does not cross-foot, and every source account that lands in no line or in two.

## Done when

- `scripts/report_tie_out.py` ran on the report, the source and the mapping the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with the report line, the column, the shown amount and the amount it should be.
- Report lines the script could not tie (no mapping, no totals rule, unreadable amount) are listed as not verified, not counted as fine.
- The reply says the check is arithmetic against the user's own mapping only.

End in exactly one state: **pass** (every mapped line ties, every total foots, every row cross-foots, every account is mapped once), **fail** (a line off from the source, a total or row that does not add up, an unmapped or twice-mapped account, a mapped line missing from the report), **not verified** (name the lines and why), or **blocked** (a missing file, no table, columns the script cannot find).

Rule set: none. The script does not check presentation or classification against IFRS, US GAAP or any local GAAP; it checks sums against the mapping the user supplies. It is not accounting or audit advice; a qualified accountant signs off on the report.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The report | a CSV, or a .md file with one pipe table; labels in the first column | ask for an export; end as blocked |
| The source | a trial balance or ledger CSV with an account column and a balance, amount, or debit and credit columns | ask for it; end as blocked |
| A mapping | CSV `account,line,sign`: which account feeds which report line | ask for it; do not invent one from account names; end as blocked |

An .xlsx is not read directly: export the sheet to CSV first, or run `sheet-audit` if it is installed for formula problems.

## Steps

The script is `scripts/report_tie_out.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/report_tie_out.py"`.

1. **Check needs.** Find the three files. Read only their header rows.
2. **Write a totals file if the report has subtotals and none exists.** One row per subtotal: `line,parts` with parts split by `;` and `-` to subtract, e.g. `Gross profit,Revenue;-Cost of sales`. Take the parts from the report's own layout and show the user the file before running; write it as a new file, never into their folder over an existing one.
3. **Run the check.**
   ```
   python3 scripts/report_tie_out.py --report <report.csv|.md> --source <tb.csv> --mapping <map.csv> [--totals totals.csv] [--column FY2026] [--cross-foot "Total=Q1,Q2,Q3,Q4"] [--scale 1000 --decimals 0 --tolerance 1]
   ```
   - `--column` names the report column that ties to the source; other columns are footed and cross-footed only.
   - A report in thousands takes `--scale 1000 --decimals 0`; set `--tolerance` to the rounding the team accepts. `references/defaults.json` holds the default and the sign convention.
   - Mapping rows with line `EXCLUDE` leave an account out on purpose (balance sheet accounts in a P&L tie-out). `41*` maps every account starting 41.
4. **If blocked on columns.** The script prints the columns it saw. Run again with `--account-col`, `--amount-col` or `--label`, and say which was used.
5. **Report.** End state first. Then each FAIL with line, column and amounts, the NOT VERIFIED items, INFO rounding notes and WARN lines.

## Rules

- Report the script's numbers. Do not re-add columns by eye or correct a figure in the reply.
- Never edit the report, the source or the mapping. Fixes are the user's to make.
- An unmapped account with a balance is a finding even when it is small: its amount is in no line.
- A WARN that the source does not net to zero points to `ledger-balance`; it does not fail this check.
- Do not guess a mapping from account names. Without the user's mapping the check is blocked.

## Not for

- Debits equal credits, entries to unknown accounts or closed periods → use `ledger-balance`.
- Bank statement against the books, line by line → use `reconcile`.
- Converted amounts and FX rates → use `fx-check`.
- What changed between two versions of a report → use `data-diff`.
- Broken formulas inside a spreadsheet → use `sheet-audit`.

## Level

- beginner: explain footing (a column adds to its total), cross-footing (a row adds to its total column) and why credit balances need sign -1.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
