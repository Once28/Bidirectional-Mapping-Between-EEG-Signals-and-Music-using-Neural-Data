---
name: cdisc-check
description: Checks SDTM domain CSVs (dm.csv, ae.csv) for required variables, controlled terms, ISO 8601 dates and unique STUDYID/USUBJID/--SEQ keys. Use when someone asks "is this SDTM data right", "check our DM and AE domains", or wants clinical study tabulations checked before a submission or data transfer; also lists subjects missing from DM. Not for any-CSV data rules (use data-check) or audit trail exports (use audit-trail-check).
license: MIT
metadata:
  pack: pharma
  version: 0.7.0
  needs: python3
---

# CDISC check

Produces, for a set of SDTM domain files, every required variable that is missing or empty, every value outside its controlled-term list, every date that is not ISO 8601, every duplicate key and every subject that is not in DM.

## Done when

- `scripts/cdisc_check.py` ran on every domain file the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its domain, line, variable and value.
- Domains the rule file does not know, values outside a partial term list, dates that write an unknown part as a dash (2026---15) and skipped .xpt files are listed as not verified, not counted as fine.
- The reply names the rule set used (from the script's `rules:` line) and says its entries are marked unverified unless the user supplied their own file.

End in exactly one state: **pass** (all checks ran and found nothing), **fail** (a required variable missing or empty, a wrong DOMAIN value, an unlisted term, a bad date, a duplicate key, a non-numeric --SEQ, a subject not in DM), **not verified** (name the domains or values that could not be checked), or **blocked** (no CSV files, only .xpt files, a file that cannot be read or names a variable twice).

The bundled `references/sdtm-rules.json` is a small example subset written from memory of SDTMIG 3.4 and CDISC Controlled Terminology, every entry marked `verified: false`. It is not the full standard and not a conformance validator such as the ones regulators use. This is not regulatory advice; a qualified person (the study's data manager or standards lead) signs off on submission data.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Domain files | CSV, one per domain, named by domain code (dm.csv, ae.csv) | ask for a CSV export; end as blocked |
| Study rule file | the SDTMIG version and CT package the study uses | the bundled example runs; say its values are unverified |

SAS transport (.xpt) files are not read: export each domain to CSV first.

## Steps

The script is `scripts/cdisc_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/cdisc_check.py"`.

1. **Check needs.** Find the domain files. Read the header rows only; do not open every record by hand.
2. **Run the check.**
   ```
   python3 scripts/cdisc_check.py <folder | dm.csv ae.csv ...> [--rules study-rules.json] [--domain AE=adverse_events.csv]
   ```
   - The domain comes from the file name. `--domain CODE=FILE` names a file called something else.
   - `--rules` takes the user's own file in the shape of `references/sdtm-rules.json`: required variables and keys per domain, and term lists per variable. A term list with `"complete": false` makes an unlisted value not verified rather than a failure.
3. **If blocked.** Say what the script printed (no CSV, only .xpt, an unreadable file) and what the user needs to export.
4. **Report.** End state first. Then each FAIL line with domain, line and value, each NOT VERIFIED line, the rule set named on the `rules:` line, and that the rule values are unverified.

## Rules

- Report the script's findings. Do not recode a value, renumber --SEQ or fix a date in the reply.
- Never edit the dataset files. Corrections go through the study's own data management process.
- Do not add terms to the rule file to make a value pass. A real term missing from the example list is the user's call, with their CT package open.
- A domain with no rules stays not verified. Do not guess its required variables.
- Line numbers count the header as line 1 and blank lines too, as a text editor shows them.

## Not for

- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- Who changed a record and when → use `audit-trail-check`.
- Requirement-to-test traceability for a validated system → use `validation-pack`.
- Case minimums and reporting clocks in a safety database export → use `pv-case-check`.
- Define-XML, ADaM datasets or full conformance rules.

## Level

- beginner: explain what SDTM, a domain, --SEQ and controlled terminology are, and why DM holds one row per subject.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
