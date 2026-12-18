---
name: pv-case-check
description: Checks a pharmacovigilance case export for the four minimum elements, dates in order, seriousness and expectedness filled, and cases late against 15-day clocks. Use when someone asks "are these ICSRs valid", "which safety cases were submitted late", or wants an adverse event case listing (patient, reporter, product, event) checked before an audit. Not for audit trail exports (use audit-trail-check) or SDTM AE datasets from a trial (use cdisc-check).
license: MIT
metadata:
  pack: pharma
  version: 0.7.0
  needs: python3
---

# PV case check

Produces, for a case export (one row per individual case safety report), the cases missing a minimum element, dates out of order, seriousness or expectedness left empty, and cases submitted late or still open past their reporting clock.

## Done when

- `scripts/pv_case_check.py` ran on the whole export, and its RESULT line is reported as it printed it.
- Each FAIL is named with its case id and the rule it broke (which element is missing, which two dates, the day count against the clock).
- Cases the script could not judge (an unreadable or partial date, an unknown seriousness value, a missing date column) are listed as not verified, never counted as fine.
- The reply names the rule set used (`ich-e2d` by default, or `eu-gvp-vi`, or the user's own file) and says its values are unverified examples.

End in exactly one state: **pass** (every case valid, dates in order, both fields filled, nothing late), **fail** (a missing minimum element, dates out of order, seriousness or expectedness empty, a late or overdue case), **not verified** (name the cases and checks that could not run), or **blocked** (no export, no cases, or columns the script cannot map).

The clocks come from `references/clock-rules.json`: ICH E2D (2003) expedited reporting (serious and unexpected, 15 calendar days from day 0) and EU GVP Module VI Rev 2 (serious 15 days, non-serious 90 days), written from memory and marked unverified. The minimum criteria are in `references/minimum-criteria.json`. This is a data check against the rules chosen. It is not regulatory or medical advice; it does not judge causality, seriousness or expectedness itself. A qualified person (the QPPV or a safety physician) signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The case export | a CSV with one row per case, or a JSON list of case objects | ask for a line listing export from the safety database; end as blocked |
| Columns | case id, patient and reporter fields, suspect product, event, receipt date, seriousness, expectedness | map them with `--map`; without exposure, onset or submission dates those checks are not verified |

A spreadsheet (.xlsx) or E2B XML is not read directly: export a line listing to CSV first.

## Steps

The script is `scripts/pv_case_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/pv_case_check.py"`.

1. **Check needs.** Find the export. Read its header row only; do not read case narratives into the reply.
2. **Pick the rule set.** Ask which clocks apply if the user has not said. `ich-e2d` is the default; `--rules eu-gvp-vi` for EU; `--rules-file` with the user's SOP clocks in the same shape.
3. **Run the check.**
   ```
   python3 scripts/pv_case_check.py <cases.csv | cases.json> [--rules ich-e2d] [--as-of YYYY-MM-DD]
   ```
   - `--as-of` decides which unsubmitted cases are overdue; default is today. State the date used.
   - Day 0 is the receipt date. A case is late when submitted more than the clock's days after day 0.
4. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map case_id="Case No" --map patient="Pt Init" --map reporter="Rep Type"` (patient and reporter can be mapped more than once), and run again. Say which mapping was used.
5. **Report.** End state first. Then each FAIL with case id and reason, the NOT VERIFIED items, warnings (duplicate case ids) and the open cases with their due dates.

## Rules

- Report the script's findings and day counts. Do not recount days by hand or decide seriousness or expectedness in the reply.
- Never edit the export. Corrections happen in the safety database, by the user.
- A case missing a minimum element is not a valid case yet: say so, and do not call it late or on time on that basis alone.
- A partial date that cannot settle the order stays not verified. Do not guess the day.
- Patient fields are personal health data: quote case ids and field names, not patient details.

## Not for

- Audit trail completeness or shared user ids → use `audit-trail-check`.
- SDTM structure of a trial's AE domain → use `cdisc-check`.
- Whether marketing claims match the label → use `label-claim-check`.
- Plain rules on any CSV (unique, not null) → use `data-check`.
- Causality assessment, MedDRA coding or writing the case narrative.

## Level

- beginner: explain day 0, what makes a case valid, and why serious unexpected cases have the shortest clock.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
