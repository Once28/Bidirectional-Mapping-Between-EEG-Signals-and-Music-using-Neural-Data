---
name: price-pack-check
description: Checks prices across pack sizes and channels: bigger packs dearer per unit, ladder gaps out of range, and a SKU priced two ways in a channel or too far apart across channels. Use when asked "is the bigger pack cheaper per unit", "check my price ladder", "any price-pack inversions" or before a price change goes to retailers. Not for SaaS plan tiers (use pricing-check), GTINs and pack data (use product-data-check) or promotion spend (use trade-spend-reconcile).
license: MIT
metadata:
  pack: cpg
  version: 0.7.0
  needs: python3
---

# Price pack check

Produces, for a consumer-goods price list, the price per unit of every pack in each product family and channel, every inversion, every ladder gap outside the agreed range, and every SKU priced inconsistently.

## Done when

- `scripts/price_pack_check.py` ran on the user's price list, and its RESULT line is reported as it printed it.
- Each inversion names the bigger and the smaller SKU, the family, the channel and both prices per unit.
- Each gap out of range gives the saving in percent and the limit it broke.
- Each SKU priced two ways in one channel, or spread too far across channels, is named with its prices.
- Rows the script could not compare (unknown unit, mass mixed with volume, unreadable price, mixed currency) are listed as not verified, not counted as fine.
- The reply says which gap and spread limits were used and that the default limits are example settings.

End in exactly one state: **pass** (no inversions, gaps in range, one price per SKU per channel), **fail** (an inversion, a gap too small or too wide, a SKU priced two ways, a spread over the limit), **not verified** (name the rows or families not compared and why), or **blocked** (no file, no rows, columns the script cannot map).

This is arithmetic on the user's own prices against limits the user sets. It does not say whether a price is right for the market or lawful under unit-pricing display rules in a given country. It is not pricing or legal advice; the pricing owner signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The price list | a CSV with one row per SKU per channel: sku, family, size (and unit), price | ask for an export; end as blocked |
| The ladder limits | the user's agreed min and max gap and channel spread, or the example ones in `references/ladder-rules.json` | run with the examples and say so |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/price_pack_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/price_pack_check.py"`.

1. **Check needs.** Find the price file. Read its header row; do not price-check rows by hand.
2. **Run the check.**
   ```
   python3 scripts/price_pack_check.py prices.csv [--min-gap 3] [--max-gap 35] [--max-spread 20] [--out unit-prices.csv]
   ```
   - Sizes may be `500` with a unit column, `500 g`, `1.5l` or `6 x 330 ml`. Units come from `references/units.json`; sizes are turned into g, ml or items before comparing.
   - The gap is the per-unit saving of each next bigger pack in the same family and channel. Use the user's own limits when they give them.
   - `--out` writes every price per unit to a new CSV; the script refuses a file that exists.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map family="Range" --map size="Net content"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with the SKUs and prices per unit, the NOT VERIFIED rows and why, the warnings (same size at two prices, a bigger pack with a lower shelf price) and the limits used.

## Rules

- Report the script's numbers. Do not work out prices per unit by eye or propose new prices in the reply unless asked.
- Never edit the price list. Changes are the user's to make in their own system.
- A SKU priced two ways in one channel stays out of that channel's ladder until the user says which price is right.
- Mass and volume in one family are not compared: say so and ask for a density or a split of the family; do not convert.
- Gap and spread limits are the user's policy. The shipped ones are examples; never call them an industry rule.

## Not for

- Plan tiers and annual discounts for a software product → use `pricing-check`.
- GTIN check digits, units of measure and pack data in a product feed → use `product-data-check`.
- Promotion spend, deductions and plans per customer → use `trade-spend-reconcile`.
- On-pack claims such as "best value" against market rules → use `retail-claim-check`.
- Shelf space and facings → use `planogram-check`.

## Level

- beginner: explain price per unit, what a price-pack inversion is and why shoppers and retailers notice it, and what a ladder gap is.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
