---
name: audit-trail-check
description: Checks an audit trail export (CSV or JSON) for entries missing who, when, what or why, generic or shared user IDs, sequence gaps, out-of-order times and changes made outside the trail. Use when someone asks "is this audit trail complete", "review the LIMS audit log before the inspection", "Part 11 audit trail review" or wants changes without a reason found. Not for linking requirements to tests (use validation-pack), signed batch steps (use batch-record-check) or app error logs (use log-triage).
license: MIT
metadata:
  pack: pharma
  version: 0.7.0
  needs: python3
---

# Audit trail check

Produces, for one audit trail export, every entry that lacks a user, a timestamp, a record, the old and new value or a reason, every generic or shared user ID, every gap or out-of-order entry, and every value that changed without a trail entry.

## Done when

- `scripts/audit_trail_check.py` ran on the export the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its row and sequence number, record and field.
- Checks that could not run (a column missing from the export, an unreadable timestamp, a record with no trail entry) are listed as not verified, not counted as fine.
- The reply says whether current record values were compared (`--records`) or only the trail itself was read.
- The reply names the rule set the reference file reads (21 CFR Part 11 section 11.10(e) and EU GMP Annex 11, 2011, section 9), says its values are not verified against the current text, and says this is not regulatory advice and that QA or another qualified person signs off.

End in exactly one state: **pass** (every entry carries who, when, what and why, in order, no gaps, no generic users, no outside changes), **fail** (any of those found), **not verified** (name the checks and rows that could not run), or **blocked** (no export, no entries, or columns the script cannot map).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The audit trail export | a CSV or JSON with one row per entry: timestamp, user, record id, and ideally sequence, field, action, old value, new value, reason | ask for the export from the system (LIMS, MES, eQMS); end as blocked |
| Current values (optional) | a CSV with record_id, field, value, optionally last_modified | without it, edits the trail never saw are found only where the trail contradicts itself; say so |

## Steps

The script is `scripts/audit_trail_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/audit_trail_check.py"`.

1. **Check needs.** Find the export. Read its header row only; do not page through entries by hand.
2. **Run the check.**
   ```
   python3 scripts/audit_trail_check.py <trail.csv | trail.json> [--records current.csv] [--max-gap-hours 24] [--allow-user svc_name]
   ```
   - `--records` compares each current value with the value the trail last set, and a record's last_modified with its last trail entry.
   - `--max-gap-hours` makes a longer silence between entries a failure; without it, gaps over the reference value are warnings.
   - `--allow-user` keeps a named service account the user confirms is not shared. Ask before adding one.
   - The generic ID list and the actions that need a reason live in `references/audit-trail-rules.json`. They are an example set; tell the user to replace them with their own SOP's list.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map user="Changed By" --map reason="Comment"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with its row, sequence number, record and field; the NOT VERIFIED lines; the warnings (time zones, long gaps, no sequence column). Then the rule set line and that a qualified person signs off.

## Rules

- Report the script's findings. Do not judge an entry fine by reading it, and do not drop a finding because a reason sounds plausible.
- Never edit the export or the records. Corrections and deviations are the user's to raise in their own quality system.
- A generic user stays a finding unless the user names it as a service account; then rerun with `--allow-user` and say so.
- A sequence gap is a finding even if the user says entries were archived: ask for the archive and check it too.
- Without a sequence column, deleted entries cannot be seen. Say this plainly; it is a limit, not a pass.
- This is a data check, not system validation, a data integrity assessment or an inspection opinion.

## Not for

- Requirements, tests and sign-offs in a traceability matrix → use `validation-pack`.
- Steps, signatures and limits in a batch record → use `batch-record-check`.
- Application or server error logs → use `log-triage`.
- What changed between two exports of a table → use `data-diff`.

## Level

- beginner: explain what each of who, when, what and why means for an inspector, and why a shared account breaks attribution.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
