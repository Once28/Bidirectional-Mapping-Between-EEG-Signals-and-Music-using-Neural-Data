---
name: investor-update-check
description: Checks the figures in an investor update (MRR, ARR, revenue, cash, burn, runway, customers, churn, headcount, growth %) against the monthly metrics sheet for that month, and against each other (ARR = MRR x 12, runway = cash / burn). Use when someone asks "do the numbers in my investor update match", "check the monthly update before it goes to investors" or "is the board update right". Not for re-running the queries behind any report (use number-trace), working out runway from a bank export (use runway) or proofreading the letter.
license: MIT
metadata:
  pack: money
  version: 0.7.0
  needs: python3
---

# Investor update check

Produces a line for every metric figure in an investor update: it matches the sheet, it is wrong (with the sheet value written the same way), or it cannot be checked; plus the update's checks against itself.

This compares the user's own figures with their own sheet. It is not financial advice, and it does not judge whether a figure is good. A qualified person (founder, finance lead or accountant) signs off what goes to investors.

## Done when

- `scripts/update_check.py` ran on the update as it will be sent and on the metrics sheet it was written from.
- Every FAIL is reported with the figure as written, its line, and the sheet value written the same way.
- Every NOT VERIFIED figure is named with its reason (no column, no month before), and the reply does not call it checked.
- The reply says that claim words ("record", "best month") and numbers not tied to a metric were not checked.

End in exactly one state: **pass** (every metric figure matches the sheet and the update agrees with itself), **fail** (a figure is wrong, or the update contradicts itself), **not verified** (a figure the sheet cannot give, or no metric figures found), or **blocked** (no update or sheet, no month column, the month is not in the sheet, no month in the update and no `--month`).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The update | a .md or .txt file; ask the user to paste it into one if it is in an email draft | end as blocked |
| The metrics sheet | a CSV with one row per month; for .xlsx, ask for a CSV export, or run `sheet-audit` on it first if installed | end as blocked |

## Steps

The script is `scripts/update_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/update_check.py"`.

1. **Check needs.**
2. **Run it.**
   ```
   python3 scripts/update_check.py update.md metrics.csv [--month 2026-11] [--map mrr="Monthly Recurring"]
   ```
   The month comes from the update's heading ("November 2026") unless `--month` is given. Sheet columns are matched by common names (mrr, arr, revenue, cash, burn, customers, new_customers, churned, headcount, gross_margin); `--map METRIC=COLUMN` names any other column.
3. **Read the NOT VERIFIED lines.** A metric with no column cannot be checked. If the sheet has it under another name, rerun with `--map`. If the figure came from somewhere else (a CRM, a survey), say so; do not mark it checked.
4. **Report.** End state first. Then each FAIL with the line, the figure as written and what the sheet gives; the NOT VERIFIED figures and why; the checks against itself; and what was not checked.

## How figures are compared

- At the precision written: "$1.2M" passes for 1,150,000 to 1,250,000; "391 customers" needs 391.
- "about", "roughly" and "~" allow 5% (`references/metrics.json`); "over", "12+" and "under" are read as limits.
- ARR with no column is MRR x 12; runway is cash / burn; churn rate is churned / customers of the month before; growth % is this month against last month, or the same month last year when the text says YoY.

## Rules

- Quote the script's lines. Do not recompute a figure by hand or decide that a near miss is "close enough".
- Never edit the update or the sheet. Suggest the corrected figure; the user changes their own draft.
- A figure the sheet cannot give stays not verified, even if it looks right.
- For figures that come from database queries rather than a monthly sheet, use `number-trace` if it is installed; otherwise say those figures were not traced.

## Not for

- Re-running the queries or file sums behind any report → use `number-trace`.
- Months of runway from a bank or ledger export → use `runway`.
- CAC, LTV or payback maths → use `unit-economics`.
- Grammar, tone or length of the letter → a copy edit (`copyedit` in the writing pack, if installed).

## Level

- beginner: explain each metric in one line (MRR is monthly recurring revenue) and why a rounded figure still passes.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
