---
name: stability-trend
description: Checks stability results against specification, trends each attribute to see if it crosses a limit before the proposed shelf life, and lists missed protocol pulls. Use when someone asks "will this batch hold a 24 month shelf life", "is anything OOS in the stability data", "which pulls are missing", or before a stability summary or shelf-life proposal. Not for batch record steps (use batch-record-check) or comparing two groups statistically (use stat-compare).
license: MIT
metadata:
  pack: pharma
  version: 0.7.0
  needs: python3
---

# Stability trend

Produces, for a stability results file, every out-of-specification result, every attribute whose fitted trend reaches a limit before the proposed shelf life (with the month), and every protocol time point that has no result.

## Done when

- `scripts/stability_trend.py` ran on the user's results with their specification, protocol and proposed shelf life, and its RESULT line is reported as it printed it.
- Each failure is named with attribute, batch, condition and month (and the crossing month for a trend).
- Results that are not numbers, attributes with no limit and series too short to trend are listed as not verified, not counted as fine.
- The reply says the trend is the fitted line, not the ICH Q1E confidence bound, and that extrapolation beyond the data was flagged.

End in exactly one state: **pass** (every result within limits, every trend stays inside to the shelf life, no missed pulls), **fail** (an OOS result, a trend crossing a limit before the shelf life, a missed protocol time point), **not verified** (name the results, attributes or series that could not be checked, or say no protocol was given), or **blocked** (no results file, no limits, no shelf life, columns the script cannot map).

The checks follow the pattern of ICH Q1A(R2) and ICH Q1E (both 2003), as named in `references/trend-settings.json` (dated, `verified: false`; a consolidated ICH Q1 revision was in draft, so confirm which version applies). This is a screening check on the user's own data against their own limits, not regulatory advice; a qualified person (QA or the stability lead) signs off the shelf life.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Results | a CSV, one row per result: batch, condition, month, attribute, result | ask for a LIMS export; end as blocked |
| Specification | a JSON or CSV of lower and upper limits per attribute, or limit columns in the results | ask for the approved specification; end as blocked |
| Proposed shelf life | a number of months | ask; end as blocked |
| Protocol | optional JSON of pull months per condition | without it, missed pulls are not verified; say so |

Spreadsheets (.xlsx) and PDF reports are not read: export the results to CSV first.

## Steps

The script is `scripts/stability_trend.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/stability_trend.py"`.

1. **Check needs.** Find the results file, the spec, the protocol and the proposed shelf life. Read the header row; do not open every result by hand.
2. **Run the check.**
   ```
   python3 scripts/stability_trend.py results.csv --spec spec.json --protocol protocol.json --shelf-life 24
   ```
   - `references/example-spec.json` and `references/example-protocol.json` show the formats; their limits and pull months are examples, not the user's product.
   - Trends run on the long-term condition only: the one marked `"long_term": true` in the protocol, or `--long-term "25C/60%RH"`. Without either, the script takes the condition with the latest time point and prints which one.
   - `--min-points` sets how many time points a trend needs (default 3, from `references/trend-settings.json`).
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map month="Pull (M)" --map result="Value"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL (OOS, TREND with crossing month, MISSING pull), the NOT VERIFIED items, and the warnings (extrapolation beyond the last time point, time points not in the protocol).

## Rules

- Report the script's numbers. Do not refit the line by eye or round a result into specification.
- Never edit the results file. An OOS result goes to the user's OOS investigation, not to a corrected value.
- A trend that stays inside on the fitted line can still fail the ICH Q1E confidence bound; say so when the margin is small.
- Accelerated data are checked against specification and for missed pulls, not trended to the shelf life.
- A missed pull is a finding even if the user says it was skipped on purpose: name it and let them cite the protocol amendment.

## Not for

- Batch record steps, signatures and in-process limits → use `batch-record-check`.
- Audit trail exports from the LIMS → use `audit-trail-check`.
- A statistical comparison of two groups or batches → use `stat-compare` if installed.
- Setting the specification or writing the stability protocol.

## Level

- beginner: explain long-term versus accelerated conditions, what a pull is, and why the fitted line is not the confidence bound.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
