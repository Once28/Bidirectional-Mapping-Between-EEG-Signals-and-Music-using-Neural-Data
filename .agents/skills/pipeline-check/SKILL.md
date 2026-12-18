---
name: pipeline-check
description: Checks a CRM deals export for open deals with no stage, amount, close date or next step, slipped close dates, overdue next steps and stale deals, then gives a weighted forecast per close month and per owner. Use when asked "review my pipeline", "which deals are stale", "what's the weighted forecast this quarter" or before a pipeline review or board meeting. Not for cleaning a lead list (use lead-list-check), checking a quote against the price list (use proposal-check) or months of cash left (use runway).
license: MIT
metadata:
  pack: sales
  version: 0.7.0
  needs: python3
---

# Pipeline check

Produces, for every open deal in a CRM export, the missing fields, slipped close dates, overdue next steps and stale deals, plus raw and weighted pipeline per close month and per owner, and coverage against a quota.

## Done when

- `scripts/pipeline_check.py` ran on the export, with the stage list (the user's own, or the example defaults named as such) and the as-of date stated.
- Every failing deal is named with what fails; the totals in the reply are the script's, not added up by hand.
- Checks that could not run (no next step or activity column) and deals that could not be checked are listed.

End in exactly one state: **pass** (every open deal is complete, current and active), **fail** (a deal misses a stage, amount, close date or next step, has slipped, has an overdue next step or is stale), **not verified** (an unknown stage, an unreadable amount or date, a check that could not run, deals left out of totals), or **blocked** (no file, an .xlsx file, a required column missing, deals in several currencies without `--currency`).

The forecast is arithmetic on the user's own export and stage probabilities. It is not a prediction of what will close.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The deals export as CSV | the path exists and ends in `.csv` | ask for an export from the CRM; for `.xlsx`, ask for a CSV export, or run `sheet-audit` first if it is installed; end as blocked |
| Stage probabilities | the user's own stages file, or the example in `references/stages.json` | use the example and say so; ask for their own |

## Steps

The script is `scripts/pipeline_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/pipeline_check.py"`.

1. **Check needs.** Read the header row of the export only.
2. **Run it.**
   ```
   python3 scripts/pipeline_check.py <deals.csv> [--as-of YYYY-MM-DD] [--stages stages.json] [--stale-days 30] [--quota 300000] [--currency USD] [--json NEW_FILE]
   ```
   - Columns are found by name. If it stops on a column, map it: `--map stage="Deal Stage" --map amount="Deal Value"`. Say which mapping was used.
   - `--stages` takes the team's own stage names and win probabilities, as in `references/stages.json` or as a plain `{"Stage": 0.4}` object. Stages named won or lost are closed and not checked.
   - Use the as-of date the user names; otherwise today. Say which.
   - If it warns that day/month order is ambiguous, ask which order the CRM uses and rerun with `--date-format %d/%m/%Y` (or `%m/%d/%Y`).
3. **If blocked on currencies.** Do not add amounts in different currencies. Ask which currency to total, rerun with `--currency`, and say the other deals were left out, or ask the user to convert first.
4. **Report.** End state first. Then each FAIL deal with its reason, the NOT VERIFIED items and checks NOT RUN, the forecast per month and per owner, totals, and coverage if a quota was given. Say whether the probabilities are the team's or the example defaults.

## Rules

- Quote the script's totals. Do not recompute the weighted forecast by hand or change a probability in the reply.
- Never edit the export or "fix" a deal's dates. Updates are made in the CRM by the deal owner.
- A deal with an unknown stage is not weighted. Do not guess its probability; ask for the stage list.
- The example probabilities are a placeholder. When they were used, the weighted figure is indicative only; say so.
- Name deals and owners as they appear in the export. Do not rank or judge sales reps.

## Not for

- Deduplicating leads or checking consent → use `lead-list-check`.
- A quote or proposal against the price list → use `proposal-check`.
- Months of cash left → use `runway`; CAC and payback → use `unit-economics`.
- Plain data rules on any CSV → use `data-check`.

## Level

- beginner: explain weighted pipeline (amount times the chance of winning), coverage, and why a stale or slipped deal matters.
- standard: as written.
- expert: FAIL and NOT VERIFIED lines, the totals and the RESULT line. Every check runs at every level.
