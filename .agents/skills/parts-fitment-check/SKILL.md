---
name: parts-fitment-check
description: Finds overlapping or gapped year ranges, unknown vehicles and conflicting variants in a parts fitment table (part, make, model, years, engine). Use when someone asks "check our fitment data before it goes live", "which parts have overlapping years", "does every vehicle in this catalog exist in our vehicle list", or a fitment or application CSV is about to be loaded or sent to a marketplace. Not for decoding or validating VINs (use vin-check) or general rules on any CSV such as not null or unique (use data-check).
license: MIT
metadata:
  pack: auto
  version: 0.7.0
  needs: python3
---

# Parts fitment check

Produces, for a parts fitment table, every overlap, duplicate and gap in the year ranges of a part on one vehicle, every row naming a vehicle the vehicle list does not have, and every part listed as fitting conflicting variants.

## Done when

- `scripts/fitment_check.py` ran on the whole fitment file, with the user's vehicle list when there is one, and its RESULT line is reported as it printed it.
- Each failure is named with its part number, vehicle, row numbers and the years involved.
- Rows the script could not read (an unreadable or open-ended year range) are listed as not verified, not counted as fine.
- Without a vehicle list, the reply says unknown vehicles were not checked.

End in exactly one state: **pass** (no overlaps, gaps, unknown vehicles or conflicts), **fail** (an overlap, a duplicate row, a gap, a vehicle not in the list, a conflict, a backwards or impossible year range, a row with no part, make or model), **not verified** (name the rows and what could not be read, or that no vehicle list was given), or **blocked** (no file, no rows, or columns the script cannot map).

The rules in `references/fitment-rules.json` (plausible years, what counts as "all engines", which positions exclude each other) are mstack defaults and examples, not an industry standard such as ACES. The script checks the table against itself and the user's own vehicle list; it does not know whether a part really fits a car.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The fitment table | a CSV with part, make, model and years (or year from and to) | ask for an export; end as blocked |
| A vehicle list | a CSV of make, model, year (or range) and engine | without it unknown vehicles are not verified; ask for one, or run with `--skip-vehicles` if the user accepts that |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/fitment_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/fitment_check.py"`.

1. **Check needs.** Find the fitment file and any vehicle list. Read the header rows only; do not walk the table by hand.
2. **Run the check.**
   ```
   python3 scripts/fitment_check.py <fitment.csv> --vehicles <vehicles.csv> [--allow-gaps] [--open-end YEAR] [--rules rules.json]
   ```
   - No vehicle list: the run ends not verified. Use `--skip-vehicles` only when the user says the table alone is enough.
   - `--allow-gaps` reports gaps as warnings, for catalogues where a part truly skips a year.
   - Open ranges such as `2019-present` need `--open-end` with the last year the user confirms.
   - `--rules` takes the user's own copy of `references/fitment-rules.json`, for example to drop the front and rear pair.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map part="Part #" --map years="Yrs"` (`--vmap` for the vehicle list), and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with part, vehicle, rows and years; the NOT VERIFIED items; warnings; and the INFO lines (gaps that are not gaps because the vehicle was not built that year, rows that could be merged, vehicles with no parts).

## Rules

- Report the script's findings. Do not decide by eye which of two overlapping rows is right.
- Never edit the fitment file. Fixes are the user's, in their own catalogue tool.
- A gap year the vehicle list does not have is not a gap: say so rather than reporting it as a failure.
- A close spelling ("Sparow" for "Sparrow") is still an unknown vehicle until the user fixes the row.
- Vehicles in the list with no parts are information, not a failure of the check.

## Not for

- Checking VINs: length, letters, check digit, model year → use `vin-check`.
- General data rules on any CSV (not null, unique, allowed values) → use `data-check`.
- What changed between two catalogue exports → use `data-diff`.
- Whether a part physically fits a vehicle; that needs the maker's data.

## Level

- beginner: explain what an overlap and a gap mean for a buyer searching by vehicle, and why "all engines" next to one engine is a contradiction.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
