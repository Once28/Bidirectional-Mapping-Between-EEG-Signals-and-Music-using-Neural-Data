---
name: runway
description: Works out months of runway from a bank or ledger export: monthly burn over the last full months, cash now, and the date cash runs out, with the months used, rows left out and a balance check. Use when someone asks "how many months of runway do we have", "when do we run out of cash", "what's our burn" or shares a bank CSV to plan hiring or fundraising. Not for tying report figures to sources (use number-trace), CAC or LTV maths (use unit-economics) or auditing an Excel model (use sheet-audit).
license: MIT
metadata:
  pack: money
  version: 0.7.0
  needs: python3
---

# Runway

Produces average monthly burn, cash now, months of runway and the run-out date from the user's own export, with every month and row it used or left out shown.

This is arithmetic on the user's own data, not financial advice. A qualified person (an accountant or finance lead) signs off any figure that goes to investors, a board or a lender.

## Done when

- `scripts/runway.py` ran on the export and its output, not a figure worked out by hand, is what the reply quotes.
- The reply names the months used, the cash figure and where it came from, and any rows left out (one-off, unreadable, after the as-of date).
- If the file has a balance column, the balance check ran: every balance equals the previous balance plus the row's amount.

End in exactly one state: **pass** (runway computed from enough full months, every row read, balances add up; a business with no net burn passes with "no run-out date"), **fail** (a balance does not add up, cash is zero or below, or runway is under the user's floor), **not verified** (too few full months, a month with no rows in the window, or unreadable rows: the figure is shown but marked unverified, never reported as the answer), or **blocked** (no date or amount column, no cash figure, an unreadable file).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The export as CSV | the path exists and ends in `.csv` | ask for it; for `.xlsx`, ask the user to export the sheet to CSV, or run `sheet-audit` first if it is installed; end as blocked |
| A cash figure | a balance column, or the user gives today's cash | ask for `--cash-now`; end as blocked |

## Steps

The script is `scripts/runway.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/runway.py"`.

1. **Check needs.**
2. **Run it.**
   ```
   python3 scripts/runway.py <export.csv> [--cash-now 240000] [--months 3] [--as-of 2026-11-30] [--floor 6] [--json NEW_FILE]
   ```
   Columns are found by name (date, amount or debit and credit, balance, and tag, category, note or description). If the script stops on a column, rerun with `--date-col`, `--amount-col`, `--debit-col`, `--credit-col` or `--balance-col`; do not edit the user's file.
3. **Look at what it left out.** The current month is left out unless `--as-of` is its last day, and the first month is left out unless the export starts on the 1st. Rows tagged "one-off" are left out of burn and listed. Ask the user whether a large row that is not tagged is really recurring; if not, they tag it and you rerun. Never drop rows yourself to change the answer.
4. **Report.** End state first, then: runway in months and the run-out date, monthly burn, cash now and its source, the months used, rows left out, and the balance check. For not verified, give the reason first and call the figure unverified.

## Rules

- Quote the script's figures. Do not recompute burn by hand or round runway up.
- A gap month, too little history or unreadable rows make the figure unverified, even if it looks plausible.
- Default settings (window, minimum months) are conventions in `references/defaults.json`; say when the user overrode them.
- Do not forecast growth, hiring or fundraising into the figure. Runway here is at the current burn.
- The script only reads the export. It never writes to it; `--json` writes a new file and refuses to overwrite.

## Not for

- Tying numbers in a report or investor update to their source → use `number-trace`.
- CAC, LTV, gross margin or payback → use `unit-economics`.
- Checking an Excel model's formulas → use `sheet-audit`.
- A revenue forecast or a budget plan.

## Level

- beginner: explain burn (money out minus money in per month), why partial months are left out, and what the run-out date means.
- standard: as written.
- expert: runway, run-out date, months used and the RESULT line. The balance check and left-out rows are reported at every level.
