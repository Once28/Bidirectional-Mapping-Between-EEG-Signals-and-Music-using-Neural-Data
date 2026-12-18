---
name: donation-reconcile
description: Reconciles donations between the donor database (CRM), the payment processor export and the bank deposits, and lists processor fees, refunds, unmatched gifts and deposits, and gifts above the threshold with no receipt. Use when someone asks "do our Stripe payouts match the bank", "reconcile this month's gifts", "which donations are missing a receipt", or closes the month for a charity. Not for grant budgets against actual spend (use grant-budget-check), invoices (use invoice-check) or any two exports compared row by row (use data-diff).
license: MIT
metadata:
  pack: nonprofit
  version: 0.7.0
  needs: python3, CSV exports of the donor database, the payment processor and the bank
---

# Donation reconcile

Produces, for one period, every gift, processor charge, refund, payout and bank deposit that does not match, every processor fee with the total, and every gift at or above the receipt threshold that has no receipt.

## Done when

- `scripts/donation_reconcile.py` ran on the user's donor, processor and bank exports, and its RESULT line is reported as it printed it.
- Each FAIL is named with its gift, transaction, payout or bank row and the two amounts that differ.
- The fee total and the refunds are listed from the script's FEE and INFO lines.
- A file not given, an unreadable amount or mixed currencies is reported as not verified, never as fine.
- The reply names the receipt rule used and says whether it was the default or the user's own.

End in exactly one state: **pass** (every gift, charge, refund, payout and deposit matches and every gift at or above the threshold has a receipt), **fail** (an unmatched gift, charge, refund or bank deposit, an amount or fee that does not add up, a missing or repeated receipt), **not verified** (name what could not be checked and why), or **blocked** (a file missing, a column the script cannot map).

The default threshold is an example from US IRS Publication 1771 (Rev. 3-2016): a written acknowledgment for a single gift of 250 dollars or more. It is in `references/receipt-threshold.json`, marked not verified. Other countries and tax statuses have other rules. This is matching and arithmetic on the organisation's own exports, not accounting, tax or legal advice; the treasurer or a qualified accountant signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Donor database export | a CSV with a gift id and an amount per gift | ask for it; end as blocked |
| Processor export | a CSV of charges, refunds, fees and payout ids (Stripe, PayPal and similar) | online gifts are not verified; ask for it |
| Bank statement | a CSV of the period's bank lines with a reference column | payouts and cheque deposits are not verified; ask for it |

A spreadsheet (.xlsx) is not read directly: export each sheet to CSV first.

## Steps

The script is `scripts/donation_reconcile.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/donation_reconcile.py"`.

1. **Check needs.** Find the three exports for the same period. Read only their header rows.
2. **Ask for the receipt rule** if the user has not said it. Use `--threshold` with their number; without it the example rule above applies, and the reply says so.
3. **Run the check.**
   ```
   python3 scripts/donation_reconcile.py --donors gifts.csv --processor processor.csv --bank bank.csv [--threshold 250] [--tolerance 0.00]
   ```
   - Gifts link to the processor by the transaction id they record (processor_ref), and cheque or cash gifts link to the bank by their deposit reference.
   - Payouts link to the bank when the bank line's reference names the payout id.
4. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map donors.amount="Gift Amt" --map bank.reference="Narrative"`, and run again. Say which mapping was used.
5. **Report.** End state first. Then each FAIL with its ids and amounts, the NOT VERIFIED items, the fee total, the refunds, and in-transit processor rows (WARN) as reconciling items.

## Rules

- Report the script's numbers. Do not match gifts or add up payouts by eye.
- Never edit the exports. Marking a gift refunded or issuing a receipt is the user's job in their own system.
- An unmatched gift stays a finding, even when the user says it is probably fine: they record why.
- A processor row with no payout id is in transit, not missing; it is listed, not failed.
- A threshold rule the user did not confirm stays labelled as the example rule.

## Not for

- Grant budget against actual spend, restricted funds, indirect cost caps → use `grant-budget-check`.
- Checking invoices to clients → use `invoice-check`.
- What changed between two versions of one export → use `data-diff`.
- Writing or sending donor receipts, or deciding whether a gift is tax-deductible.

## Level

- beginner: explain gross, fee and net, why a payout is many gifts in one bank line, and what a reconciling item is.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines, the fee total and the RESULT line. Every check runs at every level.
