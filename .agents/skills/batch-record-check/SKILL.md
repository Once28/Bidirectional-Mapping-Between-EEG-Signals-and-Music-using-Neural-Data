---
name: batch-record-check
description: Checks an executed batch record (CSV of steps) for unsigned or skipped steps, missing or same-person second checks, values outside limits with no deviation reference, and timestamps out of order. Use when someone asks "review this batch record before QA", "is every step signed", "any out-of-spec readings without a deviation" or exports an MES/eBR batch. Not for audit trail exports (use audit-trail-check), stability results over time (use stability-trend) or test traceability (use validation-pack).
license: MIT
metadata:
  pack: pharma
  version: 0.7.0
  needs: python3
---

# Batch record check

Produces, for one executed batch record, every step not performed or not signed, every missing or same-person second-person check, every recorded value outside its limits without a deviation reference, and every step whose time is earlier than the step before it.

## Done when

- `scripts/batch_record_check.py` ran on the record the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its step id and row.
- Out-of-limit values that do carry a deviation reference are listed for review, not as passes and not as failures.
- Checks that could not run (no verification-required column, an unreadable value or time) are listed as not verified, not counted as fine.
- The reply names the rule set the reference file reads (21 CFR 211.186, 211.188 and 211.192, and EU GMP Chapter 4, 2011 revision), says its values are not verified against the current text, and says this is not batch release or regulatory advice and that QA or the Qualified Person signs off.

End in exactly one state: **pass** (every step performed or N/A with a reason, signed, verified by a second person where required, values in limits or covered by a deviation, times in order), **fail** (any of those broken, or a duplicate step id), **not verified** (name the checks and steps that could not run), or **blocked** (no record, no steps, or columns the script cannot map).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The batch record | a CSV with one row per step: step, performed_by, performed_at, and ideally status, verification_required, verified_by, verified_at, value, lower_limit, upper_limit, deviation, comment | ask for the export from the MES or a typed copy of the paper record; end as blocked |
| Which steps need a second person | a verification_required column, or the step ids from the master batch record | without it that check is not verified; ask for the list |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/batch_record_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/batch_record_check.py"`.

1. **Check needs.** Find the record. Read its header row only; do not judge steps by reading them.
2. **Run the check.**
   ```
   python3 scripts/batch_record_check.py <batch.csv> [--verify-all | --verify-steps 20,30,50] [--time-format "%d/%m/%Y %H:%M"]
   ```
   - `--verify-all` or `--verify-steps` set which steps need a second person when the file has no verification_required column. Take the list from the user's master batch record; do not guess it.
   - Status words, the example deviation-number pattern and the rule set named live in `references/batch-record-rules.json`. They are an example set; tell the user to replace them with their own SOP's words.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map performed_by="Operator Initials" --map performed_at="Date/Time"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with its step and row, the REVIEW lines (out of limits with a deviation), the NOT VERIFIED lines and the warnings. Then the rule set line and that a qualified person signs off.

## Rules

- Report the script's findings. Do not clear a step because its description makes the missing signature look harmless.
- Never edit the record. Corrections, late entries and deviations are the user's to raise in their own quality system.
- A deviation reference is checked for presence only. Whether the deviation is open, closed or covers this value is for QA to confirm in the deviation system; say so for every REVIEW line.
- Limits are taken from the record itself. If the record's limits differ from the master batch record or the specification, this check cannot see it; say so.
- Times are compared in file order. A step recorded out of order is a finding even if the user says it was a late entry: a late entry needs its own documentation.
- This is a data check of one record, not batch disposition, a release decision or an inspection opinion.

## Not for

- Who changed what in a system audit trail → use `audit-trail-check`.
- Stability results against shelf life → use `stability-trend`.
- Requirements, tests and sign-offs in a traceability matrix → use `validation-pack`.
- Plain data rules on any CSV (not null, unique, ranges) → use `data-check`.

## Level

- beginner: explain what a second-person check is, why a deviation reference is needed for an out-of-limit value, and what a late entry means.
- standard: as written.
- expert: the FAIL, REVIEW and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
