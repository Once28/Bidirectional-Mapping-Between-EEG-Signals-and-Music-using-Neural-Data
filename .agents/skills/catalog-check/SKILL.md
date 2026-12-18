---
name: catalog-check
description: Checks a product catalog (.csv, .json) for missing title, price, image, stock or category, duplicate SKUs or titles, broken variants and invalid prices or stock. Use when asked "is my product list ready to import", "find duplicate SKUs", "check my Shopify products export" or "are my variants set up right". Not for channel feed rules (use feed-check), cart and tax maths (use price-tax-check) or generic CSV rules (use data-check).
license: MIT
metadata:
  pack: commerce
  version: 0.7.0
  needs: python3
---

# Catalog check

Produces, for a product catalog export, every product with a missing field, every duplicate SKU or title, every broken variant and every price or stock value that is not a valid number.

## Done when

- `scripts/catalog_check.py` ran on the whole catalog the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its row (or item) number and SKU.
- Variants whose options could not be compared (no option columns found) are listed as not verified, not counted as fine.
- The reply says image links were not fetched, and that the required field list is mstack's default, not a channel's rule.

End in exactly one state: **pass** (every product complete, no duplicates, valid prices and stock, sound variants), **fail** (a missing field, a duplicate SKU or title, a bad price or stock value, an orphan variant, two variants with the same options), **not verified** (variants found but their options could not be compared; say which), or **blocked** (no file, no products, or a column the script cannot map).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The catalog | a .csv/.tsv with one row per product or variant, or a .json list of products | ask for an export from the store; end as blocked |

A spreadsheet (.xlsx) is not read directly: export it to CSV first.

## Steps

The script is `scripts/catalog_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/catalog_check.py"`.

1. **Check needs.** Find the catalog file. Read its header row only; do not read every product by hand.
2. **Run the check.**
   ```
   python3 scripts/catalog_check.py <products.csv | products.json> [--option Size --option Colour] [--decimals 2] [--allow-zero-price]
   ```
   - Variants are rows with a parent value (`parent_sku`, `item_group_id`, `handle`). A variant may take its title, image and category from its parent; a parent row may leave price and stock empty.
   - Option columns are found by name (option1..3, size, color, colour, material, style). Name others with `--option`.
   - `--decimals 0` for currencies without minor units. `--allow-zero-price` only when the user says free items are intended.
   - `--json-out .mstack/catalog-report.json` saves the findings to a new file; it refuses to overwrite.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map sku="Item code" --map stock="Qty on hand"`, and run again. Say which mapping was used.
4. **If not verified.** Ask which columns hold the variant options, rerun with `--option`, and report the second run.
5. **Report.** End state first. Then each FAIL with its row and SKU, the NOT VERIFIED items, warnings (image values that are not links, mixed option columns) and the out-of-stock list.

## Rules

- Report the script's findings. Do not decide by eye that two SKUs are "really the same product".
- Never edit or reorder the catalog. Corrections are the user's to make in their store or sheet.
- A duplicate title across two different products is a finding even when the user calls them separate items; say so and let them rename one.
- Out-of-stock products are information, not a failure.
- Required fields come from `references/required-fields.json`. If the user's store needs more (brand, GTIN, weight), add them there in a copy and say so; a channel's own rules belong to `feed-check`.

## Not for

- A feed for Google Merchant, Meta or a marketplace against that channel's rules → use `feed-check`.
- Cart totals, discounts, shipping and tax on orders → use `price-tax-check`.
- Testing checkout with test orders → use `order-flow-test`.
- Plain rules on any CSV (not null, unique, ranges) → use `data-check`.
- Whether image links load → use `link-check` if installed.
- Whether the prices themselves make sense as tiers → use `pricing-check`.

## Level

- beginner: explain what a SKU, a parent and a variant are, and why two variants with the same size and colour break a product page.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
