---
name: validation-pack
description: Checks computer system validation evidence in CSV files as a traceability matrix, with every requirement tested, every test signed and dated, and every failed test given a deviation. Use when someone asks "is our validation pack complete", "which URS items have no test", "are all the IQ OQ PQ scripts signed off", or before a validation summary report or an inspection. Not for audit trail exports (use audit-trail-check), batch record steps (use batch-record-check) or spec-to-code coverage in software (use trace).
license: MIT
metadata:
  pack: pharma
  version: 0.7.0
  needs: python3
---

# Validation pack

Produces, for a set of validation CSV files, a traceability matrix and every gap in it: requirements with no test, tests with no or an unknown requirement, tests with no result or no dated, named sign-off, sign-offs dated before execution, and failed tests with no deviation.

## Done when

- `scripts/validation_pack.py` ran on the user's requirements, tests and results (and deviations, if they have one), and its RESULT line is reported as it printed it.
- Each failure is named with its requirement or test id.
- Unknown result words and unreadable dates are listed as not verified, not counted as fine.
- The reply names the rule set the script prints and says the matrix was checked, not the validation itself.

End in exactly one state: **pass** (every requirement covered, every test has a signed result, every failure has a deviation), **fail** (any of those missing, a duplicate id, a sign-off before execution, a deviation not in the deviations file), **not verified** (name the tests and what could not be read), or **blocked** (a file missing or empty, a column the script cannot map).

The checks follow traceability and signature expectations in the style of ISPE GAMP 5 Second Edition (2022), 21 CFR Part 11 and EU GMP Annex 11, as named in `references/rule-set.json` (dated, `verified: false`). This is a completeness check on the user's own records, not regulatory or legal advice; a qualified person (validation lead or QA) signs off the validation.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Requirements | a CSV with one row per requirement id (URS, FS) | ask for an export from the requirements tool; end as blocked |
| Tests | a CSV with one row per test and the requirement ids it covers | ask for the test script index; end as blocked |
| Results | a CSV with one row per execution, or result columns in the tests file | ask for the execution log; end as blocked |
| Deviations | optional CSV of deviation ids | without it, deviation references are checked for presence only; say so |

Spreadsheets (.xlsx) and PDFs are not read: export each sheet to CSV first.

## Steps

The script is `scripts/validation_pack.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/validation_pack.py"`.

1. **Check needs.** Find the files. Read their header rows only; do not open every row by hand.
2. **Run the check.**
   ```
   python3 scripts/validation_pack.py <folder> [--out matrix.csv]
   python3 scripts/validation_pack.py --requirements urs.csv --tests ts.csv --results tr.csv [--deviations dev.csv]
   ```
   - `--out` writes the matrix to a new file and refuses to overwrite one.
   - `--date-format %d/%m/%Y` reads dates that are not YYYY-MM-DD.
   - Result words (Pass, Fail, Not run) come from `references/result-values.json`. If the user's template uses other words, they add them there; do not guess what "Inconclusive" means.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map test_id="Script No"` or, for one file only, `--map results.signed_by="QA Reviewer"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with its id, each NOT VERIFIED item, then the warnings (re-executed tests, a tester signing their own test, a requirement whose only tests failed). Say where the matrix was written if `--out` was used.

## Rules

- Report the script's findings. Do not mark a test passed, add a sign-off or invent a deviation number in the reply.
- Never edit the user's files. Corrections are made in their own document system under change control.
- A test re-executed after a failure is judged on its latest run; the earlier failure still needs its deviation in the user's records, and the reply says so.
- A sign-off by the same person who ran the test is a warning here; whether it is allowed is set by the user's own procedure.
- Whether the tests are good enough for the risk of each requirement is a judgement for a qualified person, not this check.

## Not for

- Who changed what in an audit trail export → use `audit-trail-check`.
- Steps and signatures in a batch record → use `batch-record-check`.
- Requirement ids in a software spec traced to code and commits → use `trace`.
- Writing the test cases themselves → use `test-cases`.
- Plain column rules on any CSV → use `data-check`.

## Level

- beginner: explain what a traceability matrix is, what a deviation is for, and why a sign-off needs a name and a date.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
