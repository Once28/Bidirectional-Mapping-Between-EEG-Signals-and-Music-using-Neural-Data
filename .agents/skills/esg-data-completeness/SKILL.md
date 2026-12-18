---
name: esg-data-completeness
description: Checks ESG report data against a disclosure checklist: each metric present per period and site with unit, source and owner, and unexplained year-on-year jumps. Use when someone asks "is our sustainability data complete", "which ESG metrics are missing for 2025", "who owns this number", or before a CSRD, GRI or ISSB report goes to review or assurance. Not for recomputing scope 1, 2 or 3 emissions (use emissions-calc), generic rules on any CSV (use data-check) or comparing two exports (use data-diff).
license: MIT
metadata:
  pack: esg
  version: 0.7.0
  needs: python3
---

# ESG data completeness

Produces, for an ESG data file and the user's disclosure checklist, every required data point that is missing, reported twice or left without a value, unit, source or owner, and every year-on-year change above the threshold that has no explanation.

## Done when

- `scripts/esg_completeness.py` ran on the user's data file and checklist, and its RESULT line is reported as it printed it.
- Each failure is named with its metric, period and site.
- Items the script could not check (a value that is not a number, a change across two different units) are listed as not verified, not counted as fine.
- The reply names the checklist's framework and version as the script printed them, and says the numbers themselves were not checked.

End in exactly one state: **pass** (every required point is there, once, with value, unit, source and owner, and every large change is explained), **fail** (a missing or duplicated point, a blank field, a wrong unit, an unexplained change), **not verified** (name the items and what could not be checked), or **blocked** (no data file, no checklist, or columns the script cannot map).

ESG reporting is regulated in many places (CSRD with ESRS in the EU, for example). This skill checks completeness only against the checklist the user gives, and that checklist decides which framework and version is covered. `references/example-checklist.json` is a made-up example, not ESRS, GRI or ISSB. This is not legal, reporting or assurance advice; a qualified person (the reporting lead or the assurance provider) signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The data file | a CSV or JSON with one row per metric, period and site | ask for an export; end as blocked |
| The checklist | a JSON of required metrics, periods, sites and units | ask for it, or offer to draft one from the user's own list in the format of `references/example-checklist.json`; end as blocked until they confirm it |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first, or run `sheet-audit` first if it is installed. Wide data (one column per year) needs reshaping to one row per value first.

## Steps

The script is `scripts/esg_completeness.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/esg_completeness.py"`.

1. **Check needs.** Find the data file and the checklist. Read the data's header row and the checklist's metric list; do not read every row by hand.
2. **Run the check.**
   ```
   python3 scripts/esg_completeness.py <data.csv | data.json> <checklist.json> [--threshold 20] [--out .mstack/esg-completeness.json]
   ```
   - The change threshold comes from `--threshold`, else the checklist's `yoy_threshold_percent`, else `references/defaults.json` (20%, an mstack default no framework sets). A metric may set its own.
   - A change counts as explained when the later year's row has text in an explanation or comment column.
   - `--out` writes the findings as JSON to a new file and refuses to overwrite one.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map metric="KPI code" --map site=Facility`, and run again. Say which mapping was used.
4. **Report.** End state first. Then the framework and version line, each FAIL with metric, period and site, the NOT VERIFIED items, warnings (sites not on the checklist) and the explained changes as information.

## Rules

- Report the script's findings. Do not fill a gap, guess an owner or convert a unit in the reply.
- Never edit the data file or the checklist. Corrections are the user's to make in their own system.
- A change above the threshold is a finding even when it looks plausible; the explanation belongs in the data, where a reviewer will look for it.
- Rows the script lists as not on the checklist were not checked. Say so; do not call them fine.
- Whether a number is correct, and whether the checklist matches a framework, is outside this check. Say that once.

## Not for

- Recomputing scope 1, 2 or 3 emissions from activity data and factors → use `emissions-calc`.
- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- What changed between two exports → use `data-diff`.
- Deciding which disclosures a framework requires, or writing the report text.

## Level

- beginner: explain what a disclosure checklist is, why each number needs a source and an owner, and why reviewers ask about large year-on-year changes.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines, the framework line and the RESULT line. Every check runs at every level.
