---
name: emissions-calc
description: Recomputes scope 1, 2 and 3 emissions from activity data and the user's own factor file, converting units, with totals per scope and category and rows with missing or wrong-unit factors listed. Use when asked to check our carbon numbers, recalculate the GHG inventory, see if these tCO2e figures add up, or before emissions totals go into a report. Not for whether every ESG metric is present per site and year (use esg-data-completeness) or plain rules on any CSV (use data-check).
license: MIT
metadata:
  pack: esg
  version: 0.7.0
  needs: python3, an activity data CSV, the user's emission factor file
---

# Emissions calc

Produces, from activity data and the user's chosen emission factors, the recomputed tCO2e per row, per scope and per scope and category, and lists every row that could not be computed and every stated figure that does not match.

## Done when

- `scripts/emissions_calc.py` ran on the user's activity file with the user's factor file, and its RESULT line is reported as it printed it.
- Totals per scope and per category are reported from the script, with the ones marked incomplete named as incomplete.
- Each FAIL is named with its row id and the recomputed figure; each NOT VERIFIED row is named with its reason.
- The reply says the maths was checked against the user's factors only and is not assurance.

End in exactly one state: **pass** (every row computed, stated figures and totals match), **fail** (a factor in a unit of another kind, a stated row figure or reported total that does not match, a scope other than 1 to 3, a scope 3 category outside 1 to 15, a repeated row id), **not verified** (a factor missing, a unit not in the table, an unreadable quantity; the totals are incomplete), or **blocked** (no activity file, no factor file, columns the script cannot map).

Rule set: scope numbers follow the GHG Protocol Corporate Standard (revised edition, 2004) and scope 3 category numbers the GHG Protocol Scope 3 Standard (2011), both as remembered and listed in `references/scope3-categories.json` (unverified). The script checks arithmetic and unit conversion; it does not judge whether a factor is right for the activity, region or year, or whether the inventory boundary is complete. This is not assurance, a verification statement or professional advice; a qualified person signs off before figures are published.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Activity data | a CSV with scope, activity (the factor key), quantity and unit per row | ask for an export; end as blocked |
| Factor file | the user's own factors as JSON or CSV: key, value, unit such as `kgCO2e/kWh`, source | ask for it; end as blocked. Do not supply factors from memory |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/emissions_calc.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/emissions_calc.py"`.

1. **Check needs.** Find the activity CSV and the factor file. Read the header row of each; do not open every row by hand.
2. **Run the calculation.**
   ```
   python3 scripts/emissions_calc.py <activity.csv> --factors <factors.json|csv> [--totals reported.csv] [--report-unit t|kg]
   ```
   - The activity column holds the factor key; each row is matched to the factor with that key.
   - Units convert within a kind (MWh to kWh, US gallons to litres, miles to km). Sizes come from `references/units.json`; add the user's own units with `--units file.json`.
   - A stated CO2e column on the rows (`stated_tco2e`, `co2e_kg`) is compared row by row. `--totals` compares reported scope and category totals.
   - `--tolerance` sets the percent accepted as rounding (default in `references/thresholds.json`).
   - `--out results.csv` writes per-row figures to a new file; it refuses to overwrite.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map activity="Fuel type" --map scope=GHG`, and run again. Say which mapping was used.
4. **Report.** End state first. Then the totals per scope and category, each FAIL with the row id and recomputed figure, each NOT VERIFIED row, and the warnings (possible double counts, scope 2 location and market figures added together, factors with no source).

## Rules

- Report the script's figures. Do not recompute by eye or round differently in the reply.
- Never supply or guess an emission factor. A missing factor stays not verified until the user adds one to their file.
- Never edit the activity or factor files. Corrections are the user's to make.
- A total marked incomplete is never presented as the inventory total.
- Currencies are not converted; spend in another currency than the factor's is a failure, not an exchange to guess.
- Taste is a warning (a factor with no source, a category written as text); a measurable mismatch is a failure.

## Not for

- Whether every required ESG metric is present per site and period, with owners and sources → use `esg-data-completeness`.
- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- Choosing emission factors, setting the inventory boundary, or writing the sustainability report.
- Cloud or AI usage costs → use `cost-watch` or `spend-check`.

## Level

- beginner: explain the three scopes in one line each, what a factor's unit means, and why location- and market-based scope 2 are reported separately.
- standard: as written.
- expert: the totals, the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
