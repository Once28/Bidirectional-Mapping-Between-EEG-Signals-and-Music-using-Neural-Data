---
name: settlement-reconcile
description: Reconciles captured payments against a processor settlement report and the bank deposit, with fees, refunds and chargebacks included, and lists unmatched captures and settlements. Use when asked "does the payout match what we charged", "why is the deposit short", "match our payments to the settlement report" or to close the month on card sales. Not for card numbers in logs (use card-data-scan), duplicate charges on retries (use idempotency-check) or comparing two exports (use data-diff).
license: MIT
metadata:
  pack: payments
  version: 0.7.0
  needs: python3
---

# Settlement reconcile

Produces, for one settlement period, the captures with no settlement row, the settlement charges with no capture, amounts and nets that do not add up, and the net payout recomputed from every row and compared with the bank deposit.

## Done when

- `scripts/settlement_reconcile.py` ran on the user's captures, settlement report and bank deposit, and its RESULT line is reported as it printed it.
- Each unmatched capture and settlement charge is named with its payment id and amount.
- The recomputed payout, the stated payout (if the report has one) and the deposit are given side by side, with the difference.
- Rows the script could not sort or read are listed as not verified, not counted as fine.

End in exactly one state: **pass** (every capture settled at its amount, every net is gross minus fee, the payout matches the deposit), **fail** (an unmatched capture or settlement, a different amount or currency, a net that is not gross minus fee, refunds over the captured amount, a payout or deposit that differs, an id used twice), **not verified** (name the rows or the comparison that could not run, such as no deposit given), or **blocked** (a file missing or empty, columns the script cannot map).

This is arithmetic on the user's own files. It does not check the fee rates against the processor contract, and the card network rules on chargebacks are out of scope. It is not accounting advice; a qualified person signs off on the books.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Captures | a CSV from the user's own system: payment id, amount, currency (date and status if there) | ask for an export; end as blocked |
| Settlement report | the processor's CSV: type, payment id, gross, fee, net, payout id | ask for the report of the same period; end as blocked |
| The deposit | a bank statement CSV, or the deposit amount | without it the payout is recomputed but not verified against the bank |

## Steps

The script is `scripts/settlement_reconcile.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/settlement_reconcile.py"`.

1. **Check needs.** Find the three files. Read their header rows only; do not add up rows by hand.
2. **Run the check.**
   ```
   python3 scripts/settlement_reconcile.py captures.csv settlement.csv --bank bank.csv [--payout po_ID] [--cutoff YYYY-MM-DD]
   ```
   - No bank file: `--deposit 1234.56` with one payout (or `--payout <id>`).
   - `--cutoff` puts captures after the period end in transit rather than unmatched. Ask for the period end if captures run past it.
   - Row types come from `references/row-types.json`, a small example set. A type the script does not know is not verified; add it with `--type NAME=KIND` (charge, refund, chargeback, chargeback_reversal, fee, adjustment, payout) after asking the user what it is.
   - `--out report.json` writes the findings to a new file; it refuses to overwrite.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map-settlement payment_id="Charge ID" --map-captures amount="Captured"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with the payment id and amounts, the payout line (recomputed, stated, deposit, difference), the NOT VERIFIED items, the in-transit captures and the INFO lines (refunds of earlier payments, skipped statuses).

## Rules

- Report the script's numbers. Do not recompute the payout by eye or adjust a figure in the reply.
- Never edit the captures, the report or the statement. Corrections are made in the user's own systems.
- A short deposit is a finding even when a reason seems likely (a reserve, a fee taken later): name the gap and let the user find the cause.
- Do not guess what an unknown row type means; ask, then pass `--type`.
- Fee and refund totals are information; only the matching and the arithmetic fail the check.

## Not for

- Card numbers or CVVs in code, logs or files → use `card-data-scan`.
- A payment endpoint charging twice on a retried request → use `idempotency-check`.
- Webhook signatures and duplicate events → use `webhook-replay`.
- Rows added, removed or changed between two exports → use `data-diff`.
- Invoice numbering, line maths and tax → use `invoice-check`.

## Level

- beginner: explain capture, settlement, payout and chargeback in a line each, and why a payout differs from the sum of sales.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines, the payout line and the RESULT line. Every check runs at every level.
