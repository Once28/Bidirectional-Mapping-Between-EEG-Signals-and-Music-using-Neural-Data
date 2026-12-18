---
name: trade-spend-reconcile
description: Adds up promotion spend from a trade plan, promo invoices and customer deductions per customer and period, and lists unplanned deductions, invoices without a plan and over-spend. Use when someone asks "do these deductions match the promo plan", "which retailers went over their trade budget", or wants trade spend reconciled before month end. Not for checking invoice numbering or tax maths (use invoice-check), comparing two exports row by row (use data-diff) or scoring a demand forecast (use forecast-backtest).
license: MIT
metadata:
  pack: cpg
  version: 0.7.0
  needs: python3
---

# Trade spend reconcile

Produces, per customer and period, planned spend, invoiced spend, deducted spend and what is left, with every deduction or invoice that has no plan line, every over-spend against plan and every duplicate document named.

## Done when

- `scripts/trade_spend_reconcile.py` ran on the plan and on every invoice and deduction file the user gave, and its RESULT line is reported as it printed it.
- Each unplanned deduction and each invoice without a plan is named with its document id, customer, period and amount.
- Each over-spend is named with the customer, period (and promotion, when ids are given), spent, plan and the amount over.
- Rows the script could not read and groups with more than one currency are listed as not verified, not counted as fine.
- The reply states the over-spend tolerance that was used and where it came from.

End in exactly one state: **pass** (every invoice and deduction has a plan line and no group or promotion is over plan), **fail** (an unplanned deduction, an invoice without a plan, an over-spend or a duplicate document), **not verified** (name the rows or groups and why), or **blocked** (no plan, no invoices or deductions, or columns the script cannot map).

This is arithmetic on the user's own files. It does not decide whether a deduction is valid under a customer agreement or how trade spend is booked in the accounts; finance and the account team decide that.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The plan | a CSV with customer, period (or date) and planned amount; promo id if the plan has one | ask for the trade plan export; end as blocked |
| Spend | a CSV of deductions, of promo invoices (bill-backs, scan claims), or both | ask for the export; end as blocked |

A spreadsheet (.xlsx) is not read directly: export each sheet to CSV first. Periods must be written the same way in every file; a row with only a date is put in the period `YYYY-MM`.

## Steps

The script is `scripts/trade_spend_reconcile.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/trade_spend_reconcile.py"`.

1. **Check needs.** Find the plan, invoice and deduction files. Read their header rows only; do not add up rows by hand.
2. **Run the reconciliation.**
   ```
   python3 scripts/trade_spend_reconcile.py --plan plan.csv [--invoices invoices.csv] [--deductions deductions.csv] [--tolerance-percent 0] [--out report.csv]
   ```
   - The default tolerance comes from `references/thresholds.json` and is an example setting (0%). If the user has a policy ("up to 5% over is fine"), pass it with `--tolerance-percent` and say so.
   - `--out` writes the per customer and period table to a new CSV; the script refuses to overwrite a file.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map customer="Sold-to" --map amount="Claim $" --map date="Posted"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL line with its document id and amounts, the NOT VERIFIED lines, the tolerance used, and the unspent plan lines as information.

## Rules

- Report the script's numbers. Do not recompute totals by eye or move a deduction to another period in the reply.
- Never edit the plan, invoice or deduction files. Fixes (a missing plan line, a wrong period) are the user's to make in their own system.
- An unplanned deduction stays a finding even if the user expects it to be valid: say it has no plan line and let them add one or dispute it.
- Mixed currencies in one customer and period stay not verified. Do not convert with a guessed rate.
- Unspent plan is information, not a failure.

## Not for

- Invoice numbering, line maths or tax → use `invoice-check`.
- Row-by-row changes between two exports → use `data-diff`.
- Forecast accuracy against actuals → use `forecast-backtest`.
- Price per unit across pack sizes → use `price-pack-check`.
- Deciding whether a deduction is valid under a contract, or booking the accruals.

## Level

- beginner: explain the difference between a deduction (the customer short-pays) and a promo invoice (the customer bills you), and why an unplanned deduction matters.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
