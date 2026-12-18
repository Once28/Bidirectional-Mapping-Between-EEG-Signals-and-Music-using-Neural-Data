---
name: interview-kit-check
description: Checks an interview kit so each question maps to a role skill and has a rubric with written levels, every skill is covered and no question goes to two interviewers. Use when someone asks "is my interview loop ready", "check the interview questions for this role", "did we cover every skill", or before a hiring panel starts; reads .json or .csv kits. Not for a job ad's wording or pay range (use job-post-check) or an offer letter (use offer-check).
license: MIT
metadata:
  pack: people
  version: 0.7.0
  needs: python3
---

# Interview kit check

Produces, for one interview kit or a folder of them, the questions that map to no role skill, the questions with a missing or thin rubric, the role skills no question covers, and the questions given to more than one interviewer.

## Done when

- `scripts/interview_kit_check.py` ran on every kit the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its question id (or the uncovered skill) and the interviewers involved.
- Questions the script could not check for duplicates (no interviewer) are listed as not verified, not counted as fine.
- The reply says the rubric rules are mstack defaults from `references/kit-rules.json` (checked 2026-12-10, not an official standard) and that only the structure was checked.

End in exactly one state: **pass** (every question mapped and scored, every skill covered, no duplicates), **fail** (an unmapped question, a missing rubric, too few or placeholder levels, an uncovered skill, a duplicate question or id), **not verified** (name the questions with no interviewer), or **blocked** (no kit found, unreadable file, no role skill list, no questions).

This checks the structure of a kit against mstack's own rules (kit-rules.json, version 2026-12-10). It does not check questions against employment or anti-discrimination law (for example questions about age, family, health or religion that many places bar). It is not legal or HR advice; a qualified HR or legal person signs off on the questions.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The kit | a kit .json, a questions .csv, or a folder of .json kits | ask for an export; end as blocked |
| The role's skill list | a `skills` list in the kit, or a file for `--skills` (.json list or .txt one per line) | ask for the skill list from the role profile; end as blocked |

A spreadsheet (.xlsx) or a doc is not read directly: export the questions to CSV with columns id, question, skill, interviewer and one rubric column per level.

## Steps

The script is `scripts/interview_kit_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/interview_kit_check.py"`.

1. **Check needs.** Find the kit and the role's skill list. Read the kit's top level or the CSV header; do not grade questions by hand.
2. **Run the check.**
   ```
   python3 scripts/interview_kit_check.py <kit.json | questions.csv | folder> [--skills skills.txt] [--min-levels 3]
   ```
   - `--skills` replaces the kit's own list; use it when the role profile is a separate file.
   - `--min-levels` sets the fewest rubric levels; the default comes from `references/kit-rules.json`. Use the team's own scale if they state one.
   - The script's `--help` shows the JSON kit format, including an `interviewers` list that names question ids.
3. **If blocked.** Say what the script printed (missing skill list, columns it could not find) and ask for that file. Do not invent a skill list from the questions.
4. **Report.** End state first. Then each FAIL with the question id or skill, the NOT VERIFIED questions, and the WARN lines (near-identical questions given to different interviewers) as items for a person to decide.

## Rules

- Report the script's findings. Do not rewrite questions or rubrics in the reply unless the user asks.
- Never edit the kit. Fixes are the user's to make in their own tool.
- A skill on the list with no question is a finding even if the user says another round covers it: say so and let them add that round's kit.
- A near-copy WARN is not a failure; a person decides whether two questions ask the same thing.
- Do not judge whether a question is lawful or fair; point to a qualified person for that.

## Not for

- Wording, pay range or requirements in a job ad → use `job-post-check`.
- An offer letter's salary band, equity or dates → use `offer-check`.
- A new hire's day-one checklist → use `onboarding-check`.
- Themes from interview notes or user research transcripts → use `research-synthesis`.
- Writing the interview questions themselves.

## Level

- beginner: explain why each question needs a rubric with written levels (two interviewers score the same answer the same way) and why one question per interviewer matters.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and RESULT lines. Every check runs at every level.
