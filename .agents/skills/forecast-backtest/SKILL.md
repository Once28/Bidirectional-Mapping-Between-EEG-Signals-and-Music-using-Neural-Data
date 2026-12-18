---
name: forecast-backtest
description: Scores a demand forecast against held-back actuals from CSV: MAPE, weighted MAPE and bias per SKU and region, the worst items, and the periods with no actual. Use when someone asks "how accurate was our forecast", "backtest the demand plan against what sold", "what is the WMAPE by SKU" or wants forecast error and bias checked before a planning review. Not for comparing two groups or an A/B test (use stat-compare), rules on any CSV (use data-check) or promotion spend (use trade-spend-reconcile).
license: MIT
metadata:
  pack: cpg
  version: 0.7.0
  needs: python3
---

# Forecast backtest

Produces, for a forecast and the actuals held back from it, MAPE, weighted MAPE (WMAPE) and bias per SKU and region and overall, the worst items by absolute error, and every forecast period that has no actual to score against.

## Done when

- `scripts/forecast_backtest.py` ran on the user's forecast and actuals, and its RESULT line is reported as it printed it.
- Overall WMAPE and bias are stated with the limits they were judged against, and whether those limits are the user's or the mstack defaults.
- Each FAIL names the SKU, region and number; the WORST lines are listed.
- Forecast periods with no actual, unreadable numbers and items whose actuals are all zero are listed as not verified, not counted as accurate.

End in exactly one state: **pass** (overall and every item within the WMAPE and bias limits), **fail** (a limit broken, or an actual that had no forecast), **not verified** (name the periods or items that could not be scored), or **blocked** (no file, no rows, columns the script cannot map, or the same SKU, region and period twice).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The forecast | CSV with sku, period and forecast columns (region optional) | ask for an export; end as blocked |
| The actuals | a second CSV with an actual column, or an actual column in the same file | ask for them; end as blocked |
| Limits | the team's agreed WMAPE and bias limits, if any | the defaults in `references/thresholds.json` are used and said to be defaults |

A spreadsheet (.xlsx) is not read directly: export the sheets to CSV first.

## Steps

The script is `scripts/forecast_backtest.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/forecast_backtest.py"`.

1. **Check needs.** Find the forecast and actuals files and read their header rows only. Both files need the same period spelling (2026-W01 in one and 2026-01-05 in the other will not match).
2. **Run the backtest.**
   ```
   python3 scripts/forecast_backtest.py forecast.csv actuals.csv [--max-wmape 30] [--max-bias 10] [--top 5]
   python3 scripts/forecast_backtest.py backtest.csv          # one file with both columns
   ```
   - `--max-item-wmape` and `--max-item-bias` set the per item limits; `--thresholds` takes a limits file in the format of `references/thresholds.json`.
   - `--out scores.csv` writes the per item table to a new file; it refuses to overwrite one.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map sku="Item code" --map actual="Units sold"`, and run again. Say which mapping was used.
4. **If blocked on duplicates.** Ask whether the rows should be summed (two channels in one region) or one is an error. Do not sum them yourself without that answer.
5. **Report.** End state first. Then overall MAPE, WMAPE and bias with the limits, each FAIL, the WORST items, the NOT VERIFIED periods and the WARN lines.

## Rules

- Report the script's numbers. Do not recompute errors by eye or round them differently in the reply.
- Lead with WMAPE, not MAPE. MAPE leaves out zero-actual periods and treats a 5-unit item like a 5,000-unit one; when the two disagree, say why (the WARN line names the zero periods).
- Bias sign: above 0 is over-forecast (excess stock), below 0 is under-forecast (lost sales). Say which.
- A forecast period with no actual is not a hit. It stays not verified until the actuals arrive.
- The actuals are held back: if the user says the forecast was fitted on the same periods, say the score is in-sample and flatters the model.
- The default limits are mstack starting points (verified false), not an industry benchmark. Say so when they were used.
- Never edit the forecast or actuals files.

## Not for

- Comparing two groups, an A/B test or before and after → use `stat-compare`.
- Plain rules on any CSV (unique keys, not null, ranges) → use `data-check`.
- What changed between two forecast versions → use `data-diff`.
- Promotion spend in plans, invoices and deductions → use `trade-spend-reconcile`.
- Building or tuning a forecast model.

## Level

- beginner: explain MAPE, WMAPE and bias with one item from the output, and why a zero actual breaks MAPE.
- standard: as written.
- expert: the overall line, FAIL, WORST and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
