---
name: cold-chain-check
description: Measures how long each shipment or storage unit's logger readings spent outside the allowed temperature range, against a tolerance, and flags logger gaps and implausible jumps. Use when someone asks "did this load stay cold", "how long was the fridge above 5 C", "check the reefer logger export" or before accepting or releasing a chilled or frozen shipment. Not for HACCP control point logs, limits and corrective actions (use haccp-log-check) or plain rules on any CSV (use data-check).
license: MIT
metadata:
  pack: food
  version: 0.7.0
  needs: python3
---

# Cold chain check

Produces, per shipment, logger or storage unit, the minutes spent outside the allowed temperature range, each excursion with its start, end and peak, the logger gaps where the temperature is not known, and the readings that change faster than a real load can.

## Done when

- `scripts/cold_chain_check.py` ran on every logger file the user gave, with the range they stated, and its RESULT line is reported as it printed it.
- Each failure is named with its unit, the times and the minutes (or the jump), as the script printed them.
- Units or rows the script could not check are listed as not verified, not counted as fine.
- The reply names the range and tolerance used and where they came from (the user, their plan or contract, or an example profile).

End in exactly one state: **pass** (every unit stayed within range and tolerance, no gaps, no implausible jumps), **fail** (time out of range over the tolerance, one excursion too long, still out at the last reading, a logger gap, an implausible jump), **not verified** (name the units or rows and why), or **blocked** (no logger data, no allowed range, columns the script cannot map).

The check is arithmetic against the range and tolerance the user gives, taken from their own HACCP plan, product specification or carrier contract. It does not check against any regulation or standard, and the example profiles in `references/limits.json` are made up. It is not regulatory or food-safety advice: whether product is accepted, held or destroyed after an excursion is decided by a qualified person (the food safety or quality lead).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Logger data | a CSV with a time and a temperature per row (and a shipment or unit column), or a folder of CSVs, one unit per file | ask for the logger export as CSV; end as blocked |
| The allowed range | a min and/or max from the user's plan, spec or contract | ask; the range is never guessed; end as blocked |
| Tolerance | minutes outside the range that are allowed per unit | without it any time outside fails; say so |

A logger's PDF report or an .xlsx is not read: export the readings to CSV first.

## Steps

The script is `scripts/cold_chain_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/cold_chain_check.py"`.

1. **Check needs.** Find the logger file or folder. Read its header row only; do not scan readings by hand. Ask for the range if the user has not given it.
2. **Run the check.**
   ```
   python3 scripts/cold_chain_check.py <readings.csv | folder> --min 0 --max 5 [--tolerance-minutes 30] [--max-excursion-minutes 20]
   ```
   - Frozen goods often have only an upper limit: give `--max` alone.
   - `--scale F` when the logger records Fahrenheit; the limits are then in Fahrenheit too.
   - `--max-gap-minutes` sets the longest allowed step between readings; the default is twice the unit's median interval.
   - `--max-rate` sets the fastest plausible change in degrees per minute; the default comes from `references/limits.json` and is unverified.
   - `--profile chilled-example` or `frozen-example` only for a demonstration; the script prints that they are made up.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map time="Logged at" --map temperature="Probe 1" --map unit="Trailer"`, and run again. Say which mapping was used. Day-first dates need `--time-format "%d/%m/%Y %H:%M"`.
4. **Report.** End state first. Then each FAIL with its unit, times and minutes, the NOT VERIFIED items, the warnings, and the excursions that stayed within tolerance (INFO). State the range and tolerance used.

## Rules

- Report the script's minutes and times. Do not re-add excursions by eye or round them in the reply.
- Never edit, clean or delete readings, even an obvious spike. A spike is a finding; the user decides whether the sensor was faulty.
- A logger gap is a failure of the record: the temperature in that time is unknown, and is not assumed to be fine.
- Do not tell the user the product is safe or unsafe to use. Report the measurements and name who decides.
- Excursions within the tolerance are listed, not hidden, even when the result is pass.

## Not for

- HACCP critical control point logs, corrective actions and sign-offs → use `haccp-log-check`.
- Generic rules on any CSV (not null, unique, ranges per row) → use `data-check`.
- Comparing two logger exports or two periods → use `data-diff`.
- Server or application logs → use `log-triage`.
- Setting the range, writing a HACCP plan or deciding product disposition.

## Level

- beginner: explain what an excursion, a tolerance and a logger gap mean, and why a sudden jump points at the sensor rather than the load.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines, the range used and the RESULT line. Every check runs at every level.
