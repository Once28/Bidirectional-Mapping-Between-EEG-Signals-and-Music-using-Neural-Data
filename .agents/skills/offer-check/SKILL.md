---
name: offer-check
description: Checks offer letters (.md, .json) against your salary bands and equity guideline, plus start dates, missing fields and amounts written in words vs numbers. Use when someone asks "is this offer inside the band", "check the offer letter before it goes out", or wants a batch of offers checked before sending. Not for job ads (use job-post-check), interview kits (use interview-kit-check) or new-hire checklists (use onboarding-check).
license: MIT
metadata:
  pack: people
  version: 0.7.0
  needs: python3, the user's own salary bands file
---

# Offer check

Produces, for each offer letter, every figure outside the approved band or equity guideline, every date, field or words-and-numbers mismatch, and what could not be checked.

## Done when

- `scripts/offer_check.py` ran on every offer the user gave, with the user's bands file, and its RESULT line is reported as it printed it.
- Each failure is named with the offer file and the figure the script expected (band min or max, guideline max, the date it compared).
- Offers with no band for their level and location, or with an amount or date the script could not read, are listed as not verified, not counted as fine.
- The reply names the rule set used: the bands file and its `version` line.

End in exactly one state: **pass** (every offer inside band and guideline, dates in order and in the future, fields present, words match numbers), **fail** (name each offer and check), **not verified** (no bands file, no band for a level and location, an unreadable figure; say which), or **blocked** (no offers found, a bands or required-fields file that cannot be read).

This checks the letter against the user's own bands, guideline and field list, whose version is printed on the first line. It does not check employment law (minimum wage, pay transparency, notice periods, visa terms). It is not legal or employment advice; a qualified person (HR or employment counsel) signs off before the offer goes out.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The offers | one .md, .txt or .json offer, or a folder of them | ask for the letters; end as blocked |
| Bands and equity guideline | a JSON file in the format of `references/offer-policy.json` | ask for it; without it the band and equity checks end as not verified |

A Word or PDF offer is not read: save it as Markdown or text first. The example bands in `references/offer-policy.json` are made up; never use them as the company's bands.

## Steps

The script is `scripts/offer_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/offer_check.py"`.

1. **Check needs.** Find the offer files and the bands file. If the user's bands live in a spreadsheet, ask them to export it to the JSON shape in `references/offer-policy.json`; do not type bands in from memory.
2. **Run the check.**
   ```
   python3 scripts/offer_check.py <offer.md | offers/> --bands bands.json [--as-of YYYY-MM-DD] [--required fields.json]
   ```
   - Markdown offers are read from `Label: value` lines (Level, Location, Base salary, Equity, Start date, Signing date).
   - `--as-of` sets the day used for "start date in the future"; the default is today.
   - `--required` swaps the field list in `references/required-fields.json` for the user's own.
3. **If not verified on a band.** The script names the level and location it could not find. Ask the user for that band; do not pick the nearest one.
4. **Report.** End state first. Then each FAIL with the offer and the expected figure, the NOT VERIFIED items, and the rule set line. Note any band the file marks `verified: false`.

## Rules

- Report the script's figures. Do not recompute a band or convert currencies by eye.
- Never edit the offer letters or the bands file. Corrections belong to the hiring team.
- An offer above band is a finding even when the user says it was approved: say so and ask where the exception approval is recorded.
- A level or location with no band stays not verified. Do not borrow a neighbouring band.
- Words that disagree with the number fail; which one is right is the user's call.

## Not for

- Pay ranges and wording in a job post → use `job-post-check`.
- Interview questions and rubrics → use `interview-kit-check`.
- A new hire's day-one checklist → use `onboarding-check`.
- Market pay research or drafting the offer letter itself.
- Option pool and cap table maths → use `cap-table-check`.

## Level

- beginner: explain what a salary band and a grant guideline are and why the signing date has to come before the start.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
