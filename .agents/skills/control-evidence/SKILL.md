---
name: control-evidence
description: Checks each SOC 2 or ISO 27001 control in a control list for evidence files that exist and are dated within its frequency, and lists controls with missing or stale evidence. Use when asked "is our audit evidence up to date", "which controls have no evidence", before a SOC 2 or ISO 27001 audit or a readiness review. Not for user access against a role matrix (use access-review) or whether required policies exist and were reviewed (use policy-coverage).
license: MIT
metadata:
  pack: compliance
  version: 0.7.0
  needs: python3
---

# Control evidence

Produces, for a control list, which controls have current evidence, which have none linked, which point at files that are missing or empty, and which have evidence older than the control's frequency allows.

## Done when

- `scripts/control_evidence.py` ran on the user's control list with an explicit `--as-of` date, and its RESULT line is reported as it printed it.
- Every FAIL is named with its control id and the reason: no evidence linked, missing file, empty file, stale (with its date, age and limit), dated in the future, or duplicate id.
- Controls the script could not date or whose frequency it did not know are listed as not verified, not counted as current.
- The reply says which frequency limits were used and that they come from `references/frequencies.json` or the user's own numbers.

End in exactly one state: **pass** (every applicable control has current evidence), **fail** (at least one control has missing, empty, stale or future-dated evidence, none linked, or a duplicate id), **not verified** (name the controls with an unknown frequency or undated evidence), or **blocked** (no control list, no control id column, or no evidence folder).

Rule sets: control ids are matched against the shapes of the AICPA 2017 Trust Services Criteria (SOC 2) and ISO/IEC 27001:2022 Annex A, as listed in `references/frameworks.json` (written from memory, marked not verified). The check covers existence and dates only. It does not judge whether a file proves the control operates, and it is not audit, legal or professional advice: the auditor or the compliance lead signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The control list | a CSV (one row per control) or JSON list with an id, a frequency and evidence paths | ask for an export from the GRC tool or spreadsheet; end as blocked |
| The evidence folder | the folder the evidence paths are relative to | ask where the evidence lives; end as blocked |
| The audit date | a date for `--as-of` (the audit date or today) | ask; do not assume today silently |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/control_evidence.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/control_evidence.py"`.

1. **Check needs.** Find the control list and read its header row only. Find where the evidence paths point.
2. **Run the check.**
   ```
   python3 scripts/control_evidence.py <controls.csv | controls.json> --as-of YYYY-MM-DD [--root evidence/] [--grace 14]
   ```
   - Frequencies are words (daily, weekly, monthly, quarterly, semiannual, annual) or a number of days. The day limits are in `references/frequencies.json` and are mstack defaults; if the user's policy differs, put the number of days in the frequency column.
   - Dates come from the file name (2026-11-30, 20261130, 2026-11), else an `evidence_date` column. `--use-mtime` dates the rest by modified time; say it is weak, since copying a file changes it.
   - A linked folder (with its subfolders) counts by its newest dated file; undated files in a folder that is already current are noted, not counted. Each linked path is checked on its own.
   - `--out report.csv` writes a new report and refuses to overwrite.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map control_id="Ref" --map evidence="Files"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL by control id, the NOT VERIFIED controls and why, the warnings (ids that match neither framework, controls skipped as not applicable) and the limits used.

## Rules

- Report the script's dates and ages. Do not decide by eye that a file is "recent enough".
- Never edit, rename or redate evidence files or the control list. Fixing evidence is the user's job.
- A control with an unknown frequency or undated evidence stays not verified; do not guess a date from the file's content.
- A control marked not applicable is listed as skipped, never as passed evidence.
- An id that matches neither framework is a warning only: many teams use their own control ids.

## Not for

- User accounts against a role matrix and HR roster → use `access-review`.
- Required policies, owners, versions and review dates → use `policy-coverage`.
- Plain column rules on any CSV → use `data-check`.
- Judging whether evidence proves a control works, or mapping controls between frameworks.

## Level

- beginner: explain what a control, a collection frequency and an audit window are, and why stale evidence matters to an auditor.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
