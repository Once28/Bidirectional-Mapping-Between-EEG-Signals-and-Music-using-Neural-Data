---
name: planogram-check
description: Checks a shelf plan against its fixture and listing: facings that overrun a shelf's width, products too tall for the shelf clearance, listed SKUs left off, unlisted SKUs placed, and SKUs below their minimum facings. Use when someone asks "does this planogram fit the bay", "will these facings fit on the shelf", "is every listed item on the plan", or before a shelf plan goes to stores. Not for product feed or GTIN errors (use product-data-check), price per unit across pack sizes (use price-pack-check) or plain rules on any CSV (use data-check).
license: MIT
metadata:
  pack: cpg
  version: 0.7.0
  needs: python3
---

# Planogram check

Produces, for a shelf plan, every shelf whose facings take more width than it has, every product taller than its shelf's clearance, every listed SKU not placed, every placed SKU not on the listing, and every SKU with fewer facings than its minimum.

## Done when

- `scripts/planogram_check.py` ran on the user's fixture, plan and listing files, and its RESULT line is reported as it printed it.
- Each failure is named with its shelf or SKU and the numbers: width used against shelf width, height against clearance, facings placed against the minimum.
- Placements the script could not check (no unit size, an unreadable facing count) and a missing listing are listed as not verified, not counted as fine.
- The reply says which gap, tolerance and minimum facings were used, and that the shipped defaults are mstack examples.

End in exactly one state: **pass** (every shelf fits, every product clears, the plan matches the listing), **fail** (a shelf over width, a product too tall, a listed SKU missing, an unlisted SKU placed, too few facings, a placement on a shelf the fixture does not have), **not verified** (name the placements and checks that could not run), or **blocked** (a file missing or empty, or columns the script cannot map).

This is arithmetic on the sizes and counts in the user's files. It does not judge whether the plan sells well, follows a category strategy or meets a retailer's merchandising rules beyond the numbers given.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Fixture file | a CSV with one row per shelf: shelf, width, clearance (fixture optional) | ask for the shelf sizes; end as blocked |
| Plan file | a CSV with one row per product block: shelf, sku, facings, unit width and height | ask for the planogram export; end as blocked |
| Listing | a CSV of SKUs that belong on the plan, with min_facings if known | without it the listing checks are not verified; ask for it |

Unit sizes can come from a separate `--products` file (sku, width, height) when the plan has none. A spreadsheet (.xlsx) or a planogram tool's own file is not read directly: export it to CSV first.

## Steps

The script is `scripts/planogram_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/planogram_check.py"`.

1. **Check needs.** Find the fixture, plan and listing files. Read their header rows; do not add up facings by hand.
2. **Run the check.**
   ```
   python3 scripts/planogram_check.py --fixture shelves.csv --placements plan.csv --listing listing.csv [--products sizes.csv] [--gap 0.5] [--tolerance 0] [--min-facings 2] [--unit cm]
   ```
   - All sizes are in one unit; `--unit` is only the label. If the shelf is in mm and products in cm, ask the user to convert first.
   - `--gap` adds space between neighbouring facings; `--tolerance` accepts that much overhang. Defaults are in `references/thresholds.json` (0, 0, 1 facing), mstack examples only.
   - A `stack` column (units high) multiplies the unit height for the clearance check.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map width="Facing W" --map sku="Item"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with its numbers, the NOT VERIFIED items, and the shelf fill lines as information.

## Rules

- Report the script's numbers. Do not recompute widths by eye or move products in the reply.
- Never edit the user's files. A fix (fewer facings, another shelf) is the user's or the space planner's call; offer options, do not apply them.
- A placement with no size stays not verified. Do not guess a product's width.
- Empty space on a shelf is information, not a failure.

## Not for

- GTIN check digits, units or attributes in a product feed → use `product-data-check`.
- Price per unit across pack sizes or channels → use `price-pack-check`.
- Generic rules on any CSV (not null, unique, ranges) → use `data-check`.
- Sales per shelf space, category strategy or store clustering.

## Level

- beginner: explain facings, shelf clearance and why a listing has minimum facings.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
