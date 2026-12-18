---
name: vendor-check
description: Checks a tools and subscriptions CSV: cost per month from annual, quarterly and per-seat prices, renewals due within N days, unused seats against a seat-usage file, and two tools doing one job. Use when someone asks "what do we spend on software a month", "which subscriptions renew soon", "are we paying for seats nobody uses" or "do we have two tools for the same thing". Not for a cloud or hosting usage bill (use cost-watch), months of cash left (use runway) or plain data rules on a CSV (use data-check).
license: MIT
metadata:
  pack: company
  version: 0.7.0
  needs: python3
---

# Vendor check

Produces, for a list of tools and subscriptions, the cost per month of each and in total, the renewals that need a decision soon, the seats paid for but not used, and the categories where more than one tool does the same job.

## Done when

- `scripts/vendor_check.py` ran on the user's tools file, and its RESULT line is reported as it printed it.
- Each finding is named with the tool, the date or seat count, and the cost per month where the script printed one.
- The monthly total is the script's figure, per currency, with no conversion.
- Tools the script could not read (no price, an unknown billing period, no renewal date, missing from the usage file) are listed as not verified, not counted as fine.
- The reply says whether seats were checked, and if not, why.

End in exactly one state: **pass** (no renewal in the window, no unused seats, no overlap), **fail** (a renewal due or already passed, unused seats, two tools in one category, a tool listed twice), **not verified** (name the tools and what could not be checked), or **blocked** (no file, no rows, columns the script cannot map, an output file that already exists).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The tools list | a CSV with one row per tool: name, price, billing period; ideally category, pricing (per seat or flat), seats, renewal date, currency | ask for an export; end as blocked |
| Seat usage | a CSV of tool and active seats, from each tool's admin page | without it seats are not verified; ask for it, or run with `--skip-seats` if the user says seats do not matter |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/vendor_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/vendor_check.py"`.

1. **Check needs.** Find the tools file and any seat-usage file. Read the header rows only.
2. **Run the check.**
   ```
   python3 scripts/vendor_check.py tools.csv --usage seat-usage.csv --as-of YYYY-MM-DD [--days 30] [--unused-min 1]
   ```
   - `--as-of` is the date the user gives, or today. `--days` is the renewal window; the default 30 and `--unused-min` 1 come from `references/defaults.json` and are starting values, not rules from any standard.
   - `--allow-overlap "video calls"` accepts a category where the user keeps two tools on purpose; ask before using it.
   - `--out costs.csv` writes a new file of monthly costs and refuses to overwrite one.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map price="Cost" --map period="Billed" --map active="Active users"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then the monthly total per currency, each FAIL with the tool and the figure, the NOT VERIFIED items, and warnings (more active users than seats, tools in the usage file but not in the list, tools with no category).

## Rules

- Report the script's figures. Do not recompute a price or convert a currency by eye.
- Never edit the tools or usage file. Cancelling, cutting seats or renegotiating is the user's call in each vendor's own admin page.
- A renewal date already in the past is a finding: the tool renewed without a decision, or the file is out of date.
- Two tools in one category is a finding to explain, not proof of waste; the user may keep both on purpose.
- A tool missing from the usage file stays not verified. Do not assume its seats are used.
- Contract notice periods differ; the window is the user's choice, not a legal deadline. This is not legal or procurement advice.

## Not for

- A cloud, hosting or API usage bill by service and day → use `cost-watch`.
- Months of cash left or burn → use `runway`.
- Rules on any CSV (unique, not null, ranges) → use `data-check`.
- Goals and owners → use `okr-check`; a weekly report tied to sources → use `weekly-report`.
- Choosing between two vendors → use `compare-options`.

## Level

- beginner: explain how an annual or per-seat price becomes a monthly figure, and why a renewal window matters for notice periods.
- standard: as written.
- expert: the totals, the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
