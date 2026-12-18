---
name: product-data-check
description: Checks a product feed for GTINs with a wrong check digit or length, duplicate GTINs, unknown units of measure, pack sizes that do not add up to net content, and missing category attributes. Use when someone asks "are these barcodes valid", "check my item feed before it goes to the retailer", "any duplicate EANs or UPCs", or before a GS1 or data pool upload. Not for nutrition panel maths (use nutrition-label-check), price per unit across pack sizes (use price-pack-check) or plain rules on any CSV (use data-check).
license: MIT
metadata:
  pack: cpg
  version: 0.7.0
  needs: python3
---

# Product data check

Produces, for a product feed, every GTIN that is malformed or has the wrong check digit, every GTIN used on more than one row, every unit code not in the units list, every pack size where count x unit content does not equal the net content, and every row missing an attribute its category requires.

## Done when

- `scripts/product_data_check.py` ran on the whole feed, and its RESULT line is reported as it printed it.
- Each failure is named with its row, the GTIN and the expected value (check digit, net content, missing attribute).
- Rows the script could not check (no category, a category with no rule, an unreadable number, mass against volume) are listed as not verified, not counted as fine.
- The reply says which units list and categories file were used, and that the shipped ones are examples.

End in exactly one state: **pass** (every GTIN, unit, pack size and required attribute checks out), **fail** (a bad or missing GTIN, a wrong check digit, a duplicate, an unknown unit, a pack size that does not add up, a missing required attribute), **not verified** (name the rows and what could not be checked), or **blocked** (no feed, no rows, no GTIN column, or a list file that cannot be read).

The GTIN check follows the GS1 General Specifications check digit and lengths (GTIN-8, -12, -13, -14), written from memory and marked unverified in `references/gtin-rules.json`. It does not say whether a GTIN is licensed to the brand owner or registered in a data pool. Retailer attribute rules differ; the result is a data check, not compliance sign-off, and the retailer's or data pool's own validation has the final word.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The feed | a CSV with one row per item, or a .json list of items | ask for an export; end as blocked |
| Units list | `references/units.json` (an example) or the user's own via `--units` | the example is used; say so |
| Required attributes | `references/category-attributes.json` (an example) or `--categories` | rows in other categories end not verified; ask for the attribute sheet |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first, keeping the GTIN column as text so leading zeros survive.

## Steps

The script is `scripts/product_data_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/product_data_check.py"`.

1. **Check needs.** Find the feed. Read its header row only; do not open every row by hand.
2. **Run the check.**
   ```
   python3 scripts/product_data_check.py <products.csv | products.json> [--units units.json] [--categories categories.json] [--tolerance 0]
   ```
   - GTINs are compared as GTIN-14, so `012345678905` and `0012345678905` count as one item.
   - Pack size is checked only where pack count, unit content and net content are all given. Units of the same kind are converted (g to kg, ml to l); `--tolerance` accepts a difference in the net content unit.
   - The shipped units list and categories are small examples. If the user has the retailer's attribute sheet or unit list, pass it with `--units` / `--categories` (format in `references/`).
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map gtin="EAN Code" --map net_content_uom="Unit"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with row and GTIN, the NOT VERIFIED rows, the warnings, and which lists were used.

## Rules

- Report the script's findings. Do not work out check digits by eye or correct a GTIN in the reply.
- Never edit the feed. A GTIN with a wrong check digit is fixed at its source (the brand owner's GS1 allocation), not by recomputing the last digit.
- A GTIN of 11 digits or in scientific notation usually means a spreadsheet dropped leading zeros or turned it into a number: say so.
- A category with no rule stays not verified. Do not guess which attributes a retailer requires.
- Two rows sharing a GTIN fail even when the names differ; a GTIN identifies one trade item.

## Not for

- Calories, daily values and allergens on a nutrition panel → use `nutrition-label-check`.
- Price per unit across pack sizes or channels → use `price-pack-check`.
- Claims printed on the pack → use `retail-claim-check`.
- Generic rules on any CSV (not null, unique, ranges) → use `data-check`.
- Allocating new GTINs or registering items with GS1.

## Level

- beginner: explain what a check digit is, why GTIN-12 and GTIN-13 can be the same item, and what net content means on a multipack.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
