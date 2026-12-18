---
name: rent-roll-check
description: Checks a rent roll CSV for bad lease dates, overlapping leases per unit, monthly x 12 not matching annual rent, occupancy and vacant units against the unit list, and lists leases expiring soon. Use when someone asks "check this rent roll", "do the occupancy numbers add up", "which leases expire in the next 90 days", or before a rent roll goes to a lender, buyer or owner. Not for property listings (use listing-check), plain data rules on any CSV (use data-check) or comparing two exports (use data-diff).
license: MIT
metadata:
  pack: realestate
  version: 0.7.0
  needs: python3
---

# Rent roll check

Produces, for one rent roll, every lease whose dates are wrong or overlap another on the same unit, every annual rent that is not monthly x 12, the occupied and vacant units on a given date against the unit list and the stated totals, and the leases ending within N days.

## Done when

- `scripts/rent_roll_check.py` ran on the rent roll the user gave, with the unit list or unit count if there is one, and its RESULT line is reported as it printed it.
- Each failure is named with its row, unit and the expected value.
- Leases the script could not check (no end date, an unreadable date or amount) are listed as not verified, not counted as fine.
- The reply gives the as-of date used and the expiring list for the window used.

End in exactly one state: **pass** (dates, rents, occupancy and totals check out), **fail** (a lease that ends before it starts, an overlap, an annual rent that is not monthly x 12, a unit listed vacant with a current lease or not listed vacant without one, a unit missing from the roll or the unit list, a stated total that does not match), **not verified** (name the rows and what could not be checked, including a missing unit list), or **blocked** (no file, no unit column, no rows).

This checks the rent roll against itself and the unit list given. It does not read the leases, and it is not legal, valuation or accounting advice; a qualified person signs off before a lender or buyer relies on it.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The rent roll | a CSV with one row per lease and rows for vacant units | ask for an export; end as blocked |
| The unit list | a CSV with a unit column, one unit per line, or the total unit count | without it, units missing from the roll are not verified; ask for it |
| As-of date | the report date the user names | without it the script uses today; say so |

A spreadsheet (.xlsx) is not read directly: export the rent roll sheet to CSV first, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/rent_roll_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/rent_roll_check.py"`.

1. **Check needs.** Find the rent roll and any unit list. Read the header row; do not open every row by hand.
2. **Run the check.**
   ```
   python3 scripts/rent_roll_check.py <rent-roll.csv> [--units units.csv | --total-units N] [--as-of YYYY-MM-DD] [--days 90] [--occupied N] [--vacant N]
   ```
   - `--as-of` is the date occupancy and expiries are worked out on. Use the report date if the user gives one.
   - `--days` sets the expiring window; the default comes from `references/rent-roll-defaults.json`.
   - `--occupied`, `--vacant` and `--total-units` take the totals printed on the report, so they are checked against the rows.
   - `--tolerance` sets how far annual rent may differ from monthly x 12 as rounding (default one cent).
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map unit="Apt #" --map lease_end="Expires"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with row, unit and expected value, the NOT VERIFIED items, the occupancy line, and the expiring leases.

## Rules

- Report the script's numbers. Do not recount units or recompute rents by eye.
- Never edit the rent roll. Corrections are the user's to make in their own system.
- A lease with no end date (month-to-month, holdover) stays not verified; do not invent an end date.
- An end date counts as the last day of the lease: a lease that starts on another's last day overlaps it.
- Expiring leases are information, not a failure of the check.
- Vacant status words come from `references/rent-roll-defaults.json`; if the user's system uses another word, say so and add it there with their agreement.

## Not for

- A property listing's fields, prices and duplicates → use `listing-check`.
- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- What changed between two rent roll exports → use `data-diff`.
- Reading or summarising lease contracts, or valuing the property.

## Level

- beginner: explain what a rent roll is for, what an overlap means (two tenants on paper for the same days) and why lenders compare occupancy to the unit list.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines, the occupancy line and the RESULT line. Every check runs at every level.
