---
name: access-review
description: Lists leavers still holding enabled accounts, rights beyond each role, unowned shared accounts and unapproved admins, from system user lists, an HR roster and a role matrix. Use when someone asks "who still has access after leaving", runs a quarterly user access review, or checks GitHub, AWS or app user exports before a SOC 2 or ISO 27001 audit. Not for evidence files per control (use control-evidence) or policy documents (use policy-coverage).
license: MIT
metadata:
  pack: compliance
  version: 0.7.0
  needs: python3, access list CSVs, an HR roster CSV, a role matrix CSV
---

# Access review

Produces, for a set of user access lists, the leavers who still have enabled accounts, entitlements beyond each person's role, shared and service accounts nobody owns, admin rights with no approval, and accounts that match nobody on the roster.

## Done when

- `scripts/access_review.py` ran on every access list the user gave, with the roster and role matrix, and its RESULT line is reported as it printed it.
- Each FAIL is named with its system, account and rule (leaver, beyond role, admin no approval, shared, service, not on roster).
- Accounts the script could not judge (a job role missing from the matrix, a system no role covers, an account matching two people) are listed as not verified, not counted as fine.
- The review date (`--as-of`) is stated, since who counts as a leaver depends on it.

End in exactly one state: **pass** (no leaver, nothing beyond role, every admin, shared and service account approved), **fail** (any of those found), **not verified** (name the accounts and what could not be checked), or **blocked** (a file missing, a required column the script cannot find, no roster).

Rule set: the checks are framed against the AICPA Trust Services Criteria 2017 (points of focus revised 2022) CC6.1 to CC6.3 and ISO/IEC 27001:2022 Annex A 5.15, 5.16, 5.18 and 8.2. That mapping is in `references/account-rules.json` and is not verified against the published texts. The script compares the user's own lists with each other; it does not decide what a role should be allowed. This is not audit, legal or professional advice: a qualified person (the auditor or security lead) signs off the review.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Access lists | one CSV per system, or one CSV with a system column: account, entitlement, status | ask for the user export from each system; end as blocked |
| HR roster | a CSV with email or username, job role, status and end date | leavers cannot be found; end as blocked |
| Role matrix | a CSV: job role, system, allowed entitlement (`*` for any) | without it rights beyond role are not verified; ask for it |
| Approvals | optional CSV: system, account, entitlement, approved by, expires; or an approved_by column in the access list | admin, shared and service accounts fail as unapproved |

A spreadsheet (.xlsx) is not read directly: export each sheet to CSV first.

## Steps

The script is `scripts/access_review.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/access_review.py"`.

1. **Check needs.** Find the access lists, roster, role matrix and any approvals file. Read their header rows only; do not open every row by hand.
2. **Run the review.**
   ```
   python3 scripts/access_review.py --access <files or folder> --roster roster.csv --roles roles.csv [--approvals approvals.csv] --as-of YYYY-MM-DD
   ```
   - With no system column, the file name is the system (`github.csv` is github).
   - `--dormant-days` sets when an old last sign-in gives a warning; the default is in `references/account-rules.json`.
   - `--out findings.csv` writes the findings to a new file for the audit record; it refuses to overwrite.
3. **If blocked on columns.** The script prints the columns it saw. Name them, for example `--map access.user="Login" --map roster.job_role="Title"`, and run again. Say which mapping was used.
4. **Report.** End state first, with the review date. Then each FAIL grouped by rule, with system and account; the NOT VERIFIED items; warnings (dormant accounts); and INFO lines (approved admins and shared accounts, people leaving soon).

## Rules

- Report the script's findings. Do not clear a finding because an account "looks fine" or the user says it was removed: ask for a fresh export.
- Never disable, delete or change an account, and never edit the input lists. Removing access is the user's job, in each system.
- A job role missing from the matrix stays not verified. Do not guess what a role should have.
- An approval needs a named approver; an expired approval counts as none.
- Word lists for admin, shared and service accounts are defaults; when the user's naming differs, point them to `references/account-rules.json` rather than overriding a result by hand.
- Disabled accounts of leavers are fine and are counted, not listed.

## Not for

- Whether each control has current evidence files → use `control-evidence`.
- Whether required policies exist, are owned and reviewed → use `policy-coverage`.
- Secrets, auth holes or vulnerable code in a change → use `secure`.
- Plain data rules on any CSV (unique, not null) → use `data-check`.

## Level

- beginner: explain what a leaver, least privilege and a privileged account mean to an auditor, and why a shared account needs a named owner.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
