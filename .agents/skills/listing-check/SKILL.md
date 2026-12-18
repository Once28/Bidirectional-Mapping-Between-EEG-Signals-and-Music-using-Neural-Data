---
name: listing-check
description: Checks property listings in a CSV or JSON for missing fields or photos, sizes, prices and rooms out of range, price per sq ft far from comparable listings, and duplicate addresses. Use when someone asks "check these listings before they go live", "any duplicate properties in this feed", "is one of these priced wrong", or before a listing export goes to a portal. Not for a rent roll with leases and rents (use rent-roll-check), plain rules on any CSV (use data-check) or an app store listing (use store-listing-check).
license: MIT
metadata:
  pack: realestate
  version: 0.7.0
  needs: python3
---

# Listing check

Produces, for a set of property listings, every missing field, every value out of range, every listing whose price per area sits outside a set band of its comparables, and every duplicate address or listing id.

## Done when

- `scripts/listing_check.py` ran on the listings the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its listing id and the value or the expected range.
- Listings the script could not check (an unreadable number, too few comparables for the band) are listed as not verified, not counted as fine.
- The reply names the grouping used for comparables and says the ranges, types and band are defaults unless the user set them.

End in exactly one state: **pass** (fields, ranges, types, band and addresses check out), **fail** (a missing field or photo, a value out of range, an unknown type, price per area outside the band, a duplicate address or id), **not verified** (name the listings and what could not be checked), or **blocked** (no listings, a file it cannot read, columns it cannot map).

This is a data check on the user's own listings. It is not a valuation or an appraisal, and it does not check advertising or fair-housing rules.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The listings | a CSV with one row per listing, or a JSON list | ask for an export; end as blocked |
| Comparables | enough listings of the same type (and area) in the file, or a `--comps` file | without them the band is not verified for those listings |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/listing_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/listing_check.py"`.

1. **Check needs.** Find the listings file. Read its header row only; do not open every listing by hand.
2. **Pick the grouping.** Comparables are always the same type. If the file spans several cities, postcodes or mixes sale and rent, add `--group-by <column>` for each; the script warns when a city-like column varies and is not used.
3. **Run the check.**
   ```
   python3 scripts/listing_check.py <listings.csv | listings.json> [--group-by city] [--band 30] [--min-comps 3] [--unit sqft|sqm] [--comps sold.csv]
   ```
   - Ranges come from `references/ranges.json`; narrow them for the user's market with `--price-min`, `--price-max`, `--size-min`, `--size-max`.
   - Allowed types come from `references/property-types.json`, a small example list. If the user has their own list, pass `--types <file>`.
   - `--comps` adds comparable listings (for example recent sales) that count for the band but are not checked.
4. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map address="Street" --map price="Asking" --map size="Floor m2"`, and run again. Say which mapping was used.
5. **Report.** End state first. Then each FAIL with the listing id and the value, the NOT VERIFIED items, and any WARN lines. State the grouping, band and ranges used.

## Rules

- Report the script's findings. Do not recompute prices per area by eye or correct a value in the reply.
- Never edit the listings file. Corrections are the user's to make in their own system.
- A price outside the band is a finding to check, not proof of an error: say which listing and by how much, and let the user decide whether it is a typo or a special property.
- Too few comparables stays not verified. Do not widen the band or drop `--min-comps` to make a listing pass unless the user asks.
- Duplicate addresses are matched after tidying spelling and abbreviations; different unit numbers in one building are not duplicates.

## Not for

- A rent roll, lease dates, rents and occupancy → use `rent-roll-check`.
- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- Cleaning or deduplicating the file itself → use `data-clean`.
- An app store listing → use `store-listing-check`.
- Valuing a property or writing listing copy.

## Level

- beginner: explain price per area, why comparables are grouped by type and area, and why a duplicate listing hurts on a portal.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
