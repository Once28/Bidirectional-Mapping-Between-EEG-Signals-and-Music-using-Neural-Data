---
name: policy-coverage
description: Checks policy documents against a required-policy checklist: lists each one missing, without owner, version or approval date, or not reviewed in the last 12 months as of a date. Use when someone asks "are all our policies in place for the SOC 2 audit", "which policies are overdue for review", or wants ISO 27001 policy documents checked before an audit. Not for control evidence (use control-evidence) or who has access to what (use access-review).
license: MIT
metadata:
  pack: compliance
  version: 0.7.0
  needs: python3
---

# Policy coverage

Produces, for a checklist of required policies and a folder of policy documents, the policies that are missing, the ones without an owner, version or approval date, drafts, and the ones whose last review is older than the review window on a stated date.

## Done when

- `scripts/policy_coverage.py` ran on the user's checklist and policy folder with an explicit `--as-of` date, and its RESULT line is reported as printed.
- Every required policy is named with its file and its finding: ok, FAIL (missing, no owner, no version, no approval date, draft, stale, a date after the as-of date) or NOT VERIFIED.
- Documents the script could not read (PDF, legacy .doc) are listed as not verified, not counted as fine.
- The reply names the review window used and where it came from, and says the content of the policies was not judged.

End in exactly one state: **pass** (every required policy exists, names an owner, version and approval date, and was reviewed inside the window), **fail** (at least one FAIL line), **not verified** (name the policies and what could not be read), or **blocked** (no checklist, no folder, no as-of date, a checklist with no policy column).

What this checks against: the user's own checklist and the review interval in `references/review-rules.json` (12 months, a common auditor expectation for SOC 2 and ISO/IEC 27001:2022, which asks for review "at planned intervals" without fixing one; the value is marked unverified). It does not judge whether a policy's text meets SOC 2, ISO/IEC 27001 or any law. It is not audit or legal advice; a qualified person (the compliance lead or the auditor) signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| A checklist of required policies | a CSV with a `policy` column, or a JSON list | ask for it; `references/example-checklist.json` is an example to adapt, not an official list; end as blocked |
| The policy folder | a folder of .md, .txt, .html or .docx files (subfolders are searched) | ask for its path; end as blocked |
| The as-of date | the audit date or today, YYYY-MM-DD | ask; do not assume one |
| Metadata for PDFs | `--register` CSV with policy, owner, version, approved, reviewed | without it those policies are not verified |

## Steps

The script is `scripts/policy_coverage.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/policy_coverage.py"`.

1. **Check needs.** Find the checklist and the policy folder. Read the checklist's header row only.
2. **Run the check.**
   ```
   python3 scripts/policy_coverage.py <checklist.csv|.json> <policy folder> --as-of YYYY-MM-DD [--register register.csv] [--out .mstack/policy-coverage.csv]
   ```
   - Files are matched by name or document title; a checklist `file` column names a file directly when names differ.
   - The script reads front matter, `Owner: ...` lines, `| Owner | ... |` table rows and .docx paragraphs. With no review date, the approval date counts as the last review.
   - `--window-months` and `--due-days` change the window and the early warning for one run; say so in the reply.
   - `--out` writes a new CSV of findings and refuses to overwrite one.
3. **If blocked.** Report what the script printed (the columns it saw, the missing path) and ask for the fix.
4. **If not verified.** For each PDF or unreadable file, ask for a text or .docx copy or a register row, then run again.
5. **Report.** End state first. Then each FAIL with the policy, file and reason, the NOT VERIFIED items, the WARN lines (review due soon, review before approval) and the files not on the checklist.

## Rules

- Report the script's findings. Do not read a date or owner by eye and overrule it.
- Never edit, rename or re-date a policy document. Fixes belong to the policy owner.
- A placeholder owner such as TBD is a missing owner, even if the user names one in chat: ask them to put it in the document.
- A policy due for review within the warning period is a warning, not a fail; a review even one day outside the window is a fail.
- An extra file not on the checklist is information only.

## Not for

- Evidence that each SOC 2 or ISO 27001 control operated → use `control-evidence`.
- User access lists against a role matrix and leavers → use `access-review`.
- Whether a policy's wording meets a law or a framework clause: that is for a qualified reviewer.
- Spelling and style of a policy document → use `copyedit` if installed.

## Level

- beginner: explain what an auditor expects from a policy (owner, version, approval, yearly review) and why a draft does not count.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and RESULT lines only. Every check runs at every level.
