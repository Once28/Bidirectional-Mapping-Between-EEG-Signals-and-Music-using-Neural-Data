---
name: inventory-reconcile
description: Reconciles stock on hand per SKU and location with opening stock plus receipts minus shipments plus or minus adjustments, and lists every difference, negative stock and count with no history. Use when someone asks "why doesn't my stock count match the system", "reconcile inventory for month end", "which items went negative", or has a movements export and a stock count to compare. Not for tracing a lot to customers or suppliers (use lot-trace), plain data rules on a CSV (use data-check) or comparing two exports (use data-diff).
license: MIT
metadata:
  pack: supply
  version: 0.7.0
  needs: python3
---

# Inventory reconcile

Produces, for each SKU and location, the expected stock (opening + receipts - shipments +/- adjustments) beside the stock on hand, with every difference, every negative balance and every pair that could not be reconciled.

## Done when

- `scripts/inventory_reconcile.py` ran on the user's movements file and on-hand file, and its RESULT line is reported as it printed it.
- Each difference is named with its SKU, location, on-hand and expected quantity, and its value where a unit cost was given.
- Negative stock is listed: an expected balance below zero, a negative count, and a running balance that dipped below zero on a dated day.
- Pairs the script could not reconcile (no opening balance, an unknown movement type, an unreadable quantity, mixed units) are listed as not verified, not counted as matching.

End in exactly one state: **pass** (every SKU and location reconciles), **fail** (a difference, negative stock, a SKU with stock but no count, a count with no history, a duplicate row), **not verified** (name the pairs and what was missing), or **blocked** (a file missing, columns the script cannot map, locations in one file only).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Movements | a CSV with SKU, type and quantity per row (location and date if kept) | ask for the stock ledger or movement export; end as blocked |
| Stock on hand | a CSV with SKU, location and quantity on hand (unit cost optional) | ask for the count or the system on-hand report; end as blocked |
| Opening balances | rows of type opening, or a separate opening CSV | without them the pair is not verified; ask for the closing stock of the prior period |

A spreadsheet (.xlsx) is not read directly: export each sheet to CSV first, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/inventory_reconcile.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/inventory_reconcile.py"`.

1. **Check needs.** Find the movements and on-hand files. Read their header rows and the distinct values of the type column; do not tally rows by hand.
2. **Run the check.**
   ```
   python3 scripts/inventory_reconcile.py <movements.csv> <on_hand.csv> [--opening opening.csv] [--as-of YYYY-MM-DD] [--tolerance N] [--out new.csv]
   ```
   - Movement type names come from `references/movement-types.json`. A name the user's system uses (GR, GI, 101, 601) is read with `--type-map GR=in --type-map GI=out`; ask the user what each code means rather than guessing.
   - `--as-of` is the count date: movements dated later are left out, which removes timing differences.
   - `--tolerance` is for goods measured by weight or length; counted units default to an exact match.
   - `--zero-opening` only when the user confirms the SKUs truly started at zero.
   - `--out` writes the full table to a new CSV; it refuses to overwrite.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map sku="Item code" --map on_hand="Counted"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with SKU, location, on hand, expected and value; each NOT VERIFIED pair and what is missing; warnings (undated movements); the count of pairs that reconcile.

## Rules

- Report the script's numbers. Do not recompute a balance by eye or adjust a figure in the reply.
- Never edit the movements or the count. Posting an adjustment is the user's decision, in their own system.
- A difference is a finding, not a cause. Name likely causes (a late receipt, a shipment not posted, a unit mix-up) only as questions to check.
- A negative running balance is a finding even when the closing balance matches: stock was shipped before it was received in the records.
- A movement type the user has not explained stays not verified. Do not guess its direction.

## Not for

- Following a lot forwards to customers or back to supplier lots → use `lot-trace`.
- Address, weight, HS code or Incoterm checks on shipment files → use `shipment-data-check`.
- Supplier on-time and lead-time figures → use `lead-time-report`.
- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- What changed between two exports of the same report → use `data-diff`.

## Level

- beginner: explain the roll-forward (opening + in - out +/- adjustments = closing) and why a dated running balance can go negative while the closing balance looks fine.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
