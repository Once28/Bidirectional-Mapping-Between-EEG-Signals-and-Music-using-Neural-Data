---
name: unit-economics
description: Works out CAC, LTV, LTV:CAC, payback, gross margin and churn from a table of months or quarters, each with its formula and inputs. Use when asked "what's our CAC payback", "is LTV to CAC healthy", "does each customer make money" or to check unit economics in a sheet or deck; figures the data cannot support (zero churn, no new customers) are withheld. Not for months of cash left (use runway) or comparing two prices in an experiment (use stat-compare).
license: MIT
metadata:
  pack: money
  version: 0.7.0
  needs: python3
---

# Unit economics

Produces CAC, ARPA, gross margin, churn, LTV, LTV:CAC and payback over the chosen periods, each with its formula and inputs, plus a list of figures withheld and why.

## Done when

- `scripts/unit_econ.py` ran on the user's table, with the columns mapped and the period length known.
- Every figure in the reply is copied from the script's output, with the formula line beside it. No figure is computed by hand.
- Every withheld figure is named with its reason, and targets (if any) are reported as met or missed.

End in exactly one state: **pass** (every figure computed from enough periods, every target met), **fail** (inputs contradict each other, such as more churned than active, a negative value, or a target missed), **not verified** (a figure withheld, too few periods, mixed months and quarters, unreadable values), or **blocked** (no file, a required column missing, a bad option).

This is arithmetic on the user's own numbers, not financial advice. Say that a qualified person signs off before the figures go to investors or drive spending.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| A table, one row per period | a .csv or .json path | ask for it; end as blocked |
| Columns: period, revenue, cost_of_revenue, sm_spend, new_customers, churned_customers, active_customers | the script lists what it found | map with `--map`; ask what a column means when unsure |

A workbook (.xlsx) is not read. Ask the user to export the sheet to CSV, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/unit_econ.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/unit_econ.py"`.

1. **Check needs.**
2. **Map the columns.** Run once. If it stops as blocked on a missing column, read the columns it found and map them:
   ```
   python3 scripts/unit_econ.py metrics.csv --map sm_spend="Marketing spend" --map revenue=MRR
   ```
   Ask the user when a mapping is a guess (is "Marketing" all sales and marketing spend? is "Customers" the start or end of the month?). Pass `--active-at end` when the customer count is the end of each period.
3. **Run.**
   ```
   python3 scripts/unit_econ.py metrics.csv [--periods 6] [--target ltv_cac=3] [--target payback=12] [--json NEW_FILE]
   ```
   `--periods N` keeps only the last N periods; say so in the reply. Targets are the user's own. The rules of thumb the script prints come from `references/benchmarks.json`, are marked unverified, and never fail the run.
4. **Report.** End state first. Then each figure with its formula line, the figures withheld and why, targets met or missed, and the not-advice line.

## Rules

- Never print a figure the script withheld. Zero churn means "not enough history to estimate LTV", not an infinite LTV.
- Never replace a missing input with an assumption (an industry churn rate, a guessed margin) to fill a figure. If the user gives an assumption, run again with it in the file and say the figure rests on it.
- A month and a quarter are not mixed. If the table mixes them, report not verified and ask which length to use.
- Present rules of thumb as quoted habits, not as targets the user failed.
- The script only reads. It writes nothing except the new `--json` file, and refuses an existing one.

## Not for

- Months of cash left and the run-out date → use `runway`.
- Which of two prices or plans did better in an experiment → use `stat-compare`.
- Errors inside a spreadsheet model → use `sheet-audit`.
- Checking a report's numbers against their source → use `number-trace`.

## Level

- beginner: explain each figure in one plain line (CAC is what it costs to win one customer) and why a figure was withheld.
- standard: as written.
- expert: figures, withheld list, targets and the RESULT line. Every check runs at every level.
