---
name: ad-spend-reconcile
description: Reconciles ad spend per platform, campaign and month across platform exports, agency or platform invoices and the budget plan. Use when asked "does the agency invoice match what Google Ads shows", "which campaigns went over budget", or to close the month's media spend. Lists each mismatch, invoice lines with no spend behind them, spend never billed and campaigns over budget. Not for an invoice's own numbering and tax maths (use invoice-check), cloud bills (use cost-watch) or campaign link tags (use utm-check).
license: MIT
metadata:
  pack: adtech
  version: 0.7.0
  needs: python3
---

# Ad spend reconcile

Produces, for each platform, campaign and month, the export spend next to the invoiced amount and the budget, with every gap named: a mismatch, an unmatched invoice line, spend not billed, a duplicate invoice line, or a campaign over budget.

## Done when

- `scripts/ad_spend_reconcile.py` ran on every export, invoice file and budget file the user gave, and its RESULT line is reported as it printed it.
- Each FAIL is named with its platform, campaign, month, the two amounts and, for invoice lines, the invoice number.
- Keys the script could not check (no budget line, two currencies, an unreadable amount or month, a source not given) are listed as not verified, not counted as fine.
- The reply says which tolerance and over-budget margin were used and that they are defaults unless the user set them.

End in exactly one state: **pass** (every key matches within tolerance and no campaign is over budget), **fail** (a mismatch, an unmatched or duplicate invoice line, spend with no invoice, a campaign over budget), **not verified** (name the keys and what could not be checked), or **blocked** (a file missing, no rows, or columns the script cannot map).

This is arithmetic on the user's own files. It does not judge whether a platform charged fairly or whether a credit is due. It is not accounting or audit advice; a qualified person signs off before money moves.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Platform export | a CSV per platform or one combined: platform, campaign, date or month, spend | ask for the export from the ads manager; end as blocked |
| Invoices or budget | invoice lines (number, platform, campaign, month, amount) and/or the budget plan (platform, campaign, month, budget) | with only one of them, the other check is not verified |

A spreadsheet (.xlsx) or a PDF invoice is not read directly: export the lines to CSV first.

## Steps

The script is `scripts/ad_spend_reconcile.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/ad_spend_reconcile.py"`.

1. **Check needs.** Find the export, invoice and budget files. Read only their header rows.
2. **Run the reconcile.**
   ```
   python3 scripts/ad_spend_reconcile.py --spend spend.csv --invoices invoices.csv --budget budget.csv [--from YYYY-MM] [--to YYYY-MM]
   ```
   - A single-platform export with no platform column: `--spend "Google Ads=google-export.csv"`. `--spend` repeats.
   - `--from` and `--to` limit the months, so a month not yet invoiced is left out rather than failed. Say which months were used.
   - Tolerance and over-budget margin come from `references/thresholds.json` (mstack defaults, not verified). `--tolerance`, `--tolerance-pct` and `--over-pct` set the user's own.
   - Platform names are matched through `references/platform-aliases.json`, an example list. A name the list lacks stays separate and shows up as an unmatched line; add it to a copy and pass `--aliases`.
   - `--out recon.csv` writes the per-key table to a new file; it refuses to overwrite.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map amount="Cost (USD)" --map platform=Network`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL as printed, the NOT VERIFIED items, the WARN lines (names spelled two ways) and the INFO lines (small differences inside tolerance, budgets with no spend).

## Rules

- Report the script's numbers. Do not add up spend by eye or adjust a figure in the reply.
- Never edit the exports, invoices or budget. Corrections belong in the user's own tools.
- An invoice line with no spend behind it is a finding even if the agency says it is a fee: say so and let the user add the fee to the budget or the export.
- Two currencies on one key stay not verified. Do not convert at a guessed rate.
- An invoice line with no campaign makes that platform-month reconcile as a whole; say so, because campaign-level gaps inside it are not visible.

## Not for

- An invoice's numbering, line maths and tax → use `invoice-check`.
- Cloud or API usage bills against a limit → use `cost-watch`.
- UTM tags on campaign links → use `utm-check`.
- Trackers firing before consent → use `consent-tracking-check`.
- Comparing two versions of any export row by row → use `data-diff`.

## Level

- beginner: explain why platform exports and invoices differ (invalid-traffic credits, time zones, late adjustments) and what a tolerance does.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
