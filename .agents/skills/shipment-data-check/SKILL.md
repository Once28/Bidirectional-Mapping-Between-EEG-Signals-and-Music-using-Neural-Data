---
name: shipment-data-check
description: Checks a shipment CSV or JSON for incomplete addresses, wrong country codes, weights or sizes out of range, malformed HS codes, non-2020 Incoterms and dates out of order. Use when someone asks "check this shipment export before it goes to the carrier", "are the HS codes and Incoterms right", "why did customs reject these", or wants a manifest or booking file checked. Not for stock counts (use inventory-reconcile), supplier lead times (use lead-time-report) or rules on any CSV (use data-check).
license: MIT
metadata:
  pack: supply
  version: 0.7.0
  needs: python3
---

# Shipment data check

Produces, for a file of shipments, every shipment with a missing address part, a wrong country code or postal shape, a weight or side out of range, a malformed HS code, a missing or non-2020 Incoterm, or dates out of order.

## Done when

- `scripts/shipment_check.py` ran on the whole file the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its shipment id and what was wrong (for example `UK` where `GB` is expected).
- Values the script could not read, and checks with no column, are listed as not verified, not counted as fine.
- The reply says which lists were used (ISO 3166-1 alpha-2, WCO HS 2022 structure, ICC Incoterms 2020) and that they are unverified copies in `references/`.

End in exactly one state: **pass** (every shipment checks out), **fail** (a missing address part, a bad country or postal code, a weight or side out of range, a malformed or missing HS code, a non-2020 or missing Incoterm, dates out of order, a duplicate id), **not verified** (name the shipments and values, or the checks with no column), or **blocked** (no file, no rows, no shipment id column).

This checks format and order against the ICC Incoterms 2020 list, the WCO Harmonized System 2022 code structure and ISO 3166-1 alpha-2 codes, all written from memory and marked unverified. It does not say whether an HS code is the right classification for the goods or whether an address exists. It is not customs or legal advice; a licensed customs broker or trade compliance person signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The shipments | a CSV with one row per shipment, or a .json list of flat objects | ask for an export; end as blocked |
| The carrier's limits | the user's weight and size limits, if not the example parcel limits | the defaults in `references/shipment-rules.json` are used and said to be examples |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/shipment_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/shipment_check.py"`.

1. **Check needs.** Find the shipment file. Read its header row only; do not open every row by hand.
2. **Run the check.**
   ```
   python3 scripts/shipment_check.py <shipments.csv | shipments.json> [--max-weight-kg 70] [--max-side-cm 274] [--as-of YYYY-MM-DD]
   ```
   - Freight or pallet files need their own limits: ask, then pass `--max-weight-kg` and `--max-side-cm`.
   - Units come from `weight_unit` and `dim_unit` columns, else `--weight-unit` and `--dim-unit` (default kg and cm).
   - HS codes and Incoterms are required only when ship-from and ship-to countries differ.
3. **If blocked or a check has no column.** The script prints the columns it saw. Map them, for example `--map id="Consignment" --map to_postal="Zip"`, and run again. If a check truly does not apply (no dimensions recorded), use `--skip dimensions` only after the user agrees, and say so.
4. **Report.** End state first. Then each FAIL with its shipment id, the NOT VERIFIED items, and the warnings (a sea-only Incoterm on an air or road shipment, a delivery date after today).

## Rules

- Report the script's findings. Do not correct a code or a date in the reply as if it were fixed.
- Never edit the shipment file. Corrections are the user's to make in their own system.
- A country code not in the list stays a failure that names the list; do not wave it through from memory.
- Do not suggest an HS classification for goods; that is the broker's call.
- `--skip` is never used to make a run pass; only when the user says the data does not exist.

## Not for

- Stock on hand against receipts and shipments → use `inventory-reconcile`.
- Lots traced from supplier to customer → use `lot-trace`.
- Supplier lead times and on-time percent → use `lead-time-report`.
- General rules on any CSV (not null, unique, ranges) → use `data-check`.
- Choosing an HS code, a carrier, or which Incoterm a contract should use.

## Level

- beginner: explain what an HS code and an Incoterm are, and why customs and carriers reject malformed ones.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
