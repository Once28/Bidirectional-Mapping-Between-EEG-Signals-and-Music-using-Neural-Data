---
name: weekly-report
description: Ties every number in a weekly company report (Markdown) to its source CSVs (money, sales, support, product) for the stated week, recomputes week-over-week changes and lists missing sections. Use when someone asks "do the numbers in this week's report match the data", "check the weekly update before I send it to the team" or "is the WoW right". Not for monthly investor updates (use investor-update-check), goal progress (use okr-check) or re-running the queries behind a report (use number-trace).
license: MIT
metadata:
  pack: company
  version: 0.7.0
  needs: python3
---

# Weekly report

Produces, for one weekly company report, each figure that does not match its source row for that week, each week-over-week change that does not recompute, the sections that are missing or empty, and the numbers it could not tie to any source.

## Done when

- `scripts/weekly_report.py` ran on the report and every source CSV the user named, and its RESULT line is reported as it printed it.
- Each FAIL is named with its report line, the figure as written and the source value (file, column, week).
- Every figure the script could not tie (no matching column, no row for the week, a change from zero, numbers in prose) is listed as not verified, not counted as fine.
- Missing or empty sections are listed by name.

End in exactly one state: **pass** (every metric figure and change ties to its source for the stated week, every required section is present), **fail** (a figure or change that differs, a missing or empty section, a week that contradicts `--week`), **not verified** (name the figures that could not be tied and why), or **blocked** (no report, no source CSVs, no week stated, a source with no week column).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The report | a Markdown file with a "Week of YYYY-MM-DD" line, or the week from the user | ask for it; without a week end as blocked |
| Source CSVs | one row per week with a week column (money.csv, sales.csv, support.csv, product.csv) | ask for the exports; end as blocked |

A spreadsheet (.xlsx) is not read directly: export each sheet to CSV first, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/weekly_report.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/weekly_report.py"`.

1. **Check needs.** Find the report and the folder of metric CSVs. Read their header rows only; do not tie numbers by eye.
2. **Run the check.**
   ```
   python3 scripts/weekly_report.py report.md --sources metrics/ [--week YYYY-MM-DD] [--map "Label=file.csv:column"]
   ```
   - Metric lines look like `- Revenue: $12,400 (+10.7% WoW)`; tables like `| Metric | This week | Last week | WoW |` are read too.
   - A % change is relative; `pp` or a plain number is the difference. `$12.4k` is checked to the precision shown.
   - `--sections Money,Sales` replaces the default list in `references/sections.json`.
   - `--prose warn` turns numbers in sentences into warnings instead of not verified; say so in the reply when used.
   - `--out findings.json` writes the findings to a new file; it refuses to overwrite one.
3. **If a label matches no column or two.** The script names the label. Map it, for example `--map "Burn=money.csv:expenses"`, and run again. Say which mapping was used. Do not map a label to a column that only happens to hold the same number.
4. **If blocked on the week column.** The script prints the columns it saw. Run again with `--week-column <name>`.
5. **Report.** End state first. Then each FAIL with line, figure and source value, then missing sections, then the NOT VERIFIED list and warnings.

## Rules

- Report the script's numbers. Do not recompute a change by hand or correct a figure in the reply.
- Never edit the report or the sources. Corrections are the user's to make.
- A figure with no source stays not verified, even when it looks plausible.
- A week-over-week change with no direction (no +, -, up or down) is a warning: say the direction is unstated.
- The script checks the report against the CSVs given. It does not say whether the CSVs themselves are right.

## Not for

- A monthly investor or board update → use `investor-update-check`.
- Progress against goals and key results → use `okr-check`.
- Re-running the queries or formulas behind a figure → use `number-trace`.
- Action items from meeting notes → use `meeting-actions`.
- What changed between two exports → use `data-diff`.

## Level

- beginner: explain the difference between a % change and a pp change, and what "shown precision" means for $12.4k.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
