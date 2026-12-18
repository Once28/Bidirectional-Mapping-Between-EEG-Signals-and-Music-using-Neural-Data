---
name: invoice-check
description: Checks invoices from a CSV of line items or a folder of .json invoices for gaps and duplicates in the numbering, line and total maths, tax at the stated rate, and missing or impossible due dates, and lists overdue unpaid ones. Use when someone asks "check these invoices before I send them", "are my invoice numbers in order", "did I get the tax right on these", or before invoices go to a client or an accountant. Not for plain data rules on any CSV (use data-check), comparing two exports (use data-diff) or reviewing a contract.
license: MIT
metadata:
  pack: money
  version: 0.7.0
  needs: python3
---

# Invoice check

Produces, for a set of invoices, the numbering gaps and duplicates, every line, subtotal, tax and total that does not add up, missing fields and due dates, and the unpaid invoices that are overdue.

## Done when

- `scripts/invoice_check.py` ran on every invoice the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its invoice number and the expected value.
- Invoices the script could not check (a tax code with no rate, an unreadable amount) are listed as not verified, not counted as fine.
- The reply says the tax was checked against the stated rates only.

End in exactly one state: **pass** (numbering, maths and dates check out), **fail** (a gap, a duplicate, a wrong line, subtotal, tax or total, a missing field, a due date before the issue date), **not verified** (name the invoices and what could not be checked), or **blocked** (no invoices found, or columns the script cannot map).

This is arithmetic on the user's own invoices against the rates they state. It does not say whether a rate is the legally right one for a product or a country. It is not tax or legal advice; a qualified person signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The invoices | a CSV with one row per line item, or a folder of .json invoices | ask for an export; end as blocked |
| Tax rates | a rate column on each line, or a rates file for tax codes | without them the tax is not verified; ask for the rates file |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/invoice_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/invoice_check.py"`.

1. **Check needs.** Find the invoice file or folder. Read its header row; do not open every invoice by hand.
2. **Run the check.**
   ```
   python3 scripts/invoice_check.py <invoices.csv | folder> [--rates rates.json] [--terms 30] [--as-of YYYY-MM-DD]
   ```
   - Tax codes (TAX-A, GST18) need `--rates` with the user's own file. `references/tax-rates.json` shows the format; its codes are made up and are not real rates.
   - `--terms` works out a due date the invoice leaves out and warns when a stated one differs.
   - `--decimals` and `--tolerance` set the rounding; the default accepts one cent of rounding and lists it.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map number="Inv #" --map total="Amount due"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with the invoice number and the expected value, the NOT VERIFIED items, warnings (numbers out of date order, rounding notes) and the overdue list.

## Rules

- Report the script's numbers. Do not recompute totals by eye or fix a figure in the reply.
- Never edit the invoices. Corrections are the user's to make, in their own tool.
- A missing invoice number is a finding, even if the user says it was cancelled: say so and let them record the void invoice.
- A tax code with no rate stays not verified. Do not guess a country's rate.
- Overdue invoices are information, not a failure of the check.

## Not for

- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- What changed between two exports → use `data-diff`.
- Contract terms, payment clauses or legal review of an invoice.
- Making or sending an invoice.

## Level

- beginner: explain what a numbering gap means to an auditor and how per-line and per-total tax rounding differ.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
