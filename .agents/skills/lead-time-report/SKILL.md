---
name: lead-time-report
description: Works out supplier lead times from a CSV of purchase order lines (order date to receipt date) and gives each supplier's on-time percent against the promised date, average and spread in days, late lines and outliers. Use when someone asks "which suppliers deliver late", "what is our real lead time from each vendor", "on-time delivery percent by supplier", or before a supplier review. Not for stock that does not add up (use inventory-reconcile), lot or batch tracing (use lot-trace) or a sales pipeline (use pipeline-check).
license: MIT
metadata:
  pack: supply
  version: 0.7.0
  needs: python3
---

# Lead time report

Produces, per supplier, how many order lines were received, the on-time percent against the promised date, the average, median, minimum, maximum and standard deviation of lead time in days, the late lines, the outliers, and the open orders past their promised date.

## Done when

- `scripts/lead_time_report.py` ran on the user's order file, and its RESULT line is reported as it printed it.
- The per-supplier table (received, on time, average, median, min, max, std dev) is shown from the script's output.
- Each FAIL is named with its row, PO and dates; each outlier with its PO and its days.
- Rows the script could not judge (an unreadable date, a receipt with no promised date) are listed as not verified, not counted as on time.
- The reply says which grace days and outlier rule were used, and that they are defaults from `references/thresholds.json` unless the user set them.

End in exactly one state: **pass** (dates in order, no duplicate receipts, every supplier at or above the target if one was given), **fail** (a receipt or promised date before the order date, a duplicate receipt, a supplier below the target), **not verified** (name the rows and what could not be read, or say there is no promised date column), or **blocked** (no file, no rows, columns the script cannot map, an output file that already exists).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The order lines | a CSV with supplier, order date and receipt date per line | ask for an export from the purchasing or ERP system; end as blocked |
| Promised dates | a promised, confirmed or due date column | without it on time is not verified; ask whether the system has one |
| On-time target | a percent from the user, for example 95 | without it the report lists percents and does not fail a supplier |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/lead_time_report.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/lead_time_report.py"`.

1. **Check needs.** Find the order file and read only its header row. Ask for the on-time target if the user mentioned one and gave no number.
2. **Run the report.**
   ```
   python3 scripts/lead_time_report.py <orders.csv> [--target 95] [--grace 2] [--as-of YYYY-MM-DD]
   ```
   - `--target` fails any supplier below that on-time percent. Without it no supplier fails on lateness.
   - `--grace` counts a receipt that many days after the promise as on time. The default is in `references/thresholds.json`.
   - `--as-of` is the date open orders are judged against; give it so the report can be repeated.
   - `--out summary.csv` writes the table to a new file. It refuses a name that exists.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map supplier="Vendor Name" --map receipt_date="GRN Date"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then the per-supplier table, each FAIL, the outliers, the overdue open orders, the NOT VERIFIED rows and the warnings (suppliers with too few receipts for outliers).

## Rules

- Report the script's numbers. Do not recompute a percent or an average by eye.
- Lead time is in calendar days from order to receipt. Say so; do not convert to working days in the reply.
- An outlier is a line to look at, not proof the supplier is bad. Do not drop it from the averages.
- A received line with no promised date stays not verified. Do not guess a promise from the usual lead time.
- Never edit the order file. Corrections belong in the user's own system.
- A supplier with only a few receipts gets a percent with its count beside it (2 of 3), so it is not read as a trend.

## Not for

- Stock on hand that does not match the movements → use `inventory-reconcile`.
- Tracing a lot forwards to customers or back to supplier lots → use `lot-trace`.
- Addresses, weights, HS codes or Incoterms in shipment files → use `shipment-data-check`.
- Plain data rules on any CSV (not null, unique) → use `data-check`.
- A sales pipeline or deal stages → use `pipeline-check`.

## Level

- beginner: explain lead time, on-time percent, standard deviation and why an outlier is judged against the supplier's own quartiles.
- standard: as written.
- expert: the table, the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
