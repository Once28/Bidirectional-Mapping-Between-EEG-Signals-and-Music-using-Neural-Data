---
name: claim-completeness
description: Checks a claims export (CSV or JSON) against a checklist of required fields and documents per claim type, and checks each claim's dates run policy start, loss, report, payment with the loss date inside cover. Use when someone asks "are these claims complete", "which claims are missing a police report", "is the loss date inside the policy period", or before a claims file goes to an auditor or reinsurer. Not for premium maths against expected results (use rating-test), gaps or overlaps in a rule table (use policy-rule-check) or plain data rules on any CSV (use data-check).
license: MIT
metadata:
  pack: insurance
  version: 0.7.0
  needs: python3
---

# Claim completeness

Produces, for a set of claims, every missing field and document per claim type, every date out of order, every loss date outside cover, and the claims that could not be checked.

## Done when

- `scripts/claim_completeness.py` ran on the claims the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its claim id and what is missing or which two dates are out of order.
- Claims the script could not check (a claim type not in the checklist, an unreadable date, no policy start or end) are listed as not verified, not counted as complete.
- The reply names the checklist and its version that the claims were checked against.

End in exactly one state: **pass** (every claim complete, dates in order, losses inside cover), **fail** (a missing field or document, dates out of order, a loss outside cover, a date after the as-of date, a duplicate claim id, a negative amount), **not verified** (name the claims and what could not be checked), or **blocked** (no claims found, no claim id or claim type column, or a checklist the script cannot read).

Rule set: the user's own checklist file, with the version written in it. `references/claim-checklist.json` is a made-up example (version `mstack-example-2026-12-10`); it is not any insurer's, regulator's or market's list. This checks completeness and dates only. It does not decide whether a claim is covered or should be paid, and it is not legal or claims-handling advice; a qualified claims handler signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The claims | a CSV with one row per claim, or a JSON list of claims | ask for an export; end as blocked |
| A checklist | the user's own JSON of fields and documents per claim type | without it only the made-up example runs; say so, and ask for theirs |
| Documents received | a documents column on each claim, or a CSV of claim id and document | without it every listed document shows as missing; ask for the list |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/claim_completeness.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/claim_completeness.py"`.

1. **Check needs.** Find the claims file. Read its header row; do not open every claim by hand. Ask whether the user has a checklist of their own.
2. **Run the check.**
   ```
   python3 scripts/claim_completeness.py <claims.csv | claims.json> [--checklist checklist.json] [--documents docs.csv] [--as-of YYYY-MM-DD]
   ```
   - `--checklist` takes the user's file in the format of `references/claim-checklist.json`: `common_fields` for every claim, and `fields` and `documents` per claim type.
   - Documents come from a `documents` column split on `;` or `|`, and from `--documents` (one row per document, columns `claim_id` and `document`). Names match ignoring case and punctuation.
   - `--as-of` sets the day after which a loss, report or payment date is in the future; the default is today.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map claim_id="Claim Ref" --map loss_date="Date of incident"`, and run again. Say which mapping was used.
4. **Report.** End state first, then the checklist and version used. Then each FAIL with the claim id, the NOT VERIFIED items and the warnings (a payment date with no paid amount, or the reverse).

## Rules

- Report the script's findings. Do not mark a document as received because the user says it is "somewhere".
- Never edit the claims file. Corrections are the user's to make in their claims system.
- A claim type not in the checklist stays not verified. Do not guess which documents it needs.
- When the example checklist was used, say so in the first lines of the reply: its document lists are made up.
- A loss outside cover is a finding about the record, not a decision to decline the claim.

## Not for

- Premiums from a rating engine against expected results → use `rating-test`.
- Gaps or overlaps across rule table bands → use `policy-rule-check`.
- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- What changed between two claims exports → use `data-diff`.
- Deciding cover, liability or the amount to pay.

## Level

- beginner: explain why the report date cannot come before the loss date and what "inside cover" means.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
