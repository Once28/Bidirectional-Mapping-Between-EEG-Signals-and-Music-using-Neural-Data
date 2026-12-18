---
name: gradebook-check
description: Recomputes each student's weighted total and letter grade from a gradebook CSV and its scheme (weights, drop-lowest, late penalties) and lists missing and over-maximum scores. Use when a teacher asks "are my final grades right", "check the gradebook maths", "did the late penalties and dropped quizzes get applied", or before grades are posted. Not for rubric levels and points (use rubric-check), formula errors in an .xlsx (use sheet-audit) or plain CSV rules (use data-check).
license: MIT
metadata:
  pack: edu
  version: 0.7.0
  needs: python3
---

# Gradebook check

Produces, for every student in a gradebook, the recomputed weighted total and letter grade from the stated scheme, each stated total or letter that does not match, the scores above the maximum or below zero, and the missing scores.

## Done when

- `scripts/gradebook_check.py` ran on the user's gradebook with the user's scheme, and its RESULT line is reported as it printed it.
- Each failure is named with the student id, the stated value and the recomputed one.
- Every MISSING line is reported, with how the scheme counted it.
- Students the script could not check (an unreadable cell, a blank with no missing policy, late days with no late rule) are listed as not verified, not counted as fine.
- The reply says the maths was checked against the user's scheme only.

End in exactly one state: **pass** (every total and letter matches and no score is out of range), **fail** (a wrong total or letter, a score above the maximum or below zero, weights that do not sum to 100, a drop rule that leaves nothing, a total with no letter), **not verified** (name the students and what could not be checked), or **blocked** (no gradebook, no scheme, item columns missing, no student column).

This checks arithmetic against the grading scheme in the user's own syllabus, not against any school, district or accreditation policy. It is not a judgement on whether a grade is fair; the instructor of record signs off on the grades. Gradebooks hold student records: the script reads them locally and sends nothing anywhere.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The gradebook | a CSV with one row per student and one column per graded item | ask for a CSV export from the LMS; end as blocked |
| The scheme | a JSON file of categories, weights, item maximums, drops, late rule and letter scale | write one with the user from their syllabus, in the format of `references/example-scheme.json`; end as blocked until they confirm it |

A spreadsheet (.xlsx) is not read directly: export the grades sheet to CSV first, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/gradebook_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/gradebook_check.py"`.

1. **Check needs.** Find the gradebook CSV and read only its header row. Find the scheme. If there is none, draft it from the syllabus the user gives and show it to them before running; never guess a weight or a cut-off.
2. **Run the check.**
   ```
   python3 scripts/gradebook_check.py <gradebook.csv> --scheme <scheme.json> [--tolerance 0.01] [--out computed.csv]
   ```
   - Item columns are the item names in the scheme; days late go in a column named `<item> late`.
   - `missing` in the scheme says whether a blank counts as zero or is left out; without it those students are not verified.
   - `round_before_letter` says whether the total is rounded before the letter is chosen (89.5 to 90 or not).
   - A stated total is compared at its own precision (87 against 86.996 matches); `--tolerance` adds slack.
   - `--out` writes the recomputed table to a new file and refuses to overwrite.
3. **If blocked on columns.** The script prints the columns it saw. Use `--student-col`, `--total-col` or `--letter-col`, or fix the item names in the scheme with the user, and run again. Say which was used.
4. **Report.** End state first. Then each FAIL with the student and both values, the NOT VERIFIED lines, the MISSING lines, and warnings (a category with nothing counted, ignored columns). Late penalties and dropped items from the INFO lines when the user asks how a total was built.

## Rules

- Report the script's numbers. Do not recompute a total by eye or round it differently in the reply.
- Never edit the gradebook or post grades. Corrections are the instructor's to make in their own system.
- A missing score is a finding to show, even when the scheme counts it as zero; the instructor may know it was excused.
- A score above the maximum fails unless the scheme says `extra_credit: true`; do not assume extra credit.
- Keep student ids in the reply as the gradebook has them; do not add names or other details.

## Not for

- Rubric criteria, levels and points → use `rubric-check`.
- Broken formulas, typed-over cells or links in an .xlsx workbook → use `sheet-audit`.
- Generic rules on a CSV (not null, unique, ranges) → use `data-check`.
- Alt text, captions and headings in course material → use `course-a11y-check`.
- Deciding what a grade should be, or curving grades.

## Level

- beginner: explain how drop-lowest and late penalties change a category percentage, and why rounding before the letter matters at a cut-off.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and MISSING lines and the RESULT line. Every check runs at every level.
