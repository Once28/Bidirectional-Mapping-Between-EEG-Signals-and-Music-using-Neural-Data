---
name: meter-data-check
description: Checks interval meter data (kWh or register reads) for gaps, duplicates, overlaps, negative or impossible values, spikes over a multiple of the median and registers that go down. Use when someone asks "is my smart meter data complete", "find missing intervals in this AMI export", "why does this load profile look odd", or before meter reads feed billing, settlement or analysis. Not for checking bills against a tariff (use tariff-test) or plain rules on any CSV (use data-check).
license: MIT
metadata:
  pack: energy
  version: 0.7.0
  needs: python3
---

# Meter data check

Produces, per meter, the duplicate timestamps, missing and overlapping intervals, empty, negative and too-large values, spikes above a set multiple of the meter's median, and cumulative registers that went down.

## Done when

- `scripts/meter_data_check.py` ran on every file the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its meter, row and timestamp; each gap names the missing intervals.
- The interval used per meter is stated, and whether it was given or taken from the most common step.
- Checks that could not run (an unreadable timestamp or value, a meter with too few rows, no clear interval, a median of zero) are listed as not verified, not counted as fine.
- The reply says which spike multiple was used and whether an upper limit (`--max-kwh`) was checked.

End in exactly one state: **pass** (no duplicate, gap, overlap, bad value, spike or falling register), **fail** (any of those, with the script's lines), **not verified** (name the meters and checks that could not run), or **blocked** (no file, no rows, or columns the script cannot map).

This checks the data against the limits given to the script. It does not apply a utility's or market operator's validation, estimation and editing (VEE) rules, and it does not estimate or fill missing reads. Where reads feed billing or settlement, the meter data owner signs off under their own rules.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The interval data | one or more CSV files: a timestamp, a meter id (optional for one meter), and kWh per interval or a cumulative register reading | ask for an export; end as blocked |
| The interval length | `--interval` minutes, or enough rows for the script to find the common step | without it gaps are not verified for that meter |

A spreadsheet (.xlsx) or a vendor format (Green Button XML, a meter head-end file) is not read directly: export it to CSV first.

## Steps

The script is `scripts/meter_data_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/meter_data_check.py"`.

1. **Check needs.** Find the file. Read its header row and a few lines; do not read the whole export by hand.
2. **Run the check.**
   ```
   python3 scripts/meter_data_check.py <file.csv> [more.csv] [--interval 30] [--spike-multiple 10] [--max-kwh 50]
   ```
   - `--interval` when the user knows it (15, 30, 60). Without it the most common step per meter is used and printed.
   - `--spike-multiple` sets the spike limit; the default is in `references/thresholds.json` and is an mstack starting point, not a market rule. `--spike-warn` lists spikes as warnings instead of failures.
   - `--max-kwh` is the most one interval can hold for these meters (from the meter or service rating). Without it the upper limit is not checked, and the output says so.
   - `--allow-negative` only for export or net channels, when the user says the channel can run backwards.
   - `--rollover 100000` for a register that wraps; a drop from the top of the range to near zero is then a warning.
   - `--date-format "%d/%m/%Y %H:%M"` for dates that are not ISO 8601.
   - `--out findings.csv` writes every finding to a new file; it refuses to overwrite one.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map timestamp="Logged At" --map kwh="Usage kWh"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then per meter the FAIL lines (meter, row, timestamp, value), the NOT VERIFIED lines, the warnings, the interval used and the spike multiple.

## Rules

- Report the script's findings. Do not count gaps or recompute medians by eye.
- Never edit, sort, fill or dedupe the user's file. Estimating missing reads is the meter data owner's job, under their rules.
- A duplicate with conflicting values is a finding even if one value looks right; do not pick one.
- A spike is a read to check, not proof of a fault: say so, and keep it a failure unless the user chose `--spike-warn`.
- Naive local timestamps around a clock change show up as one duplicate hour and one missing hour. Point that out when the dates fit, and suggest timestamps with a UTC offset; do not mark them fine.
- Thresholds in `references/` are unverified defaults. Name the value used.

## Not for

- Bill amounts, tariff components or time-of-use charges → use `tariff-test`.
- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- A first look at an unknown file → use `data-profile`.
- Filling gaps or estimating reads, or forecasting load.

## Level

- beginner: explain interval data versus register reads, what a gap means for a bill, and why a spike needs checking rather than deleting.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
