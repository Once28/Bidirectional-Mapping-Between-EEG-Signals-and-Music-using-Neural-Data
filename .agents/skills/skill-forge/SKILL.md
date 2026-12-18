---
name: skill-forge
description: Finds tasks the user keeps asking for in saved Claude Code sessions that no installed skill covers, then drafts a new mstack skill for one on its own branch and runs the validator on it. Use when the user asks "what do I keep doing by hand", "which of my repeated tasks needs a skill", "turn this chore I repeat into a skill" or wants a new skill drafted from past sessions. Not for finding an existing skill (use mstack), vetting someone else's skill before install (use skill-check) or tuning a skill that already exists (use skill-evolve).
license: MIT
metadata:
  pack: evolve
  version: 0.7.0
  needs: python3, git
---

# Skill forge

Produces a ranked list of repeated requests that no skill covers, and for the one the user picks, a draft skill on a branch `forge/<name>` that passes the repository validator and its own case script. Nothing merges itself.

## Done when

- `scripts/forge.py scan` ran on the transcripts, and the candidates quoted are its output, not a list typed by the model.
- The user chose one candidate and a name; `scaffold` wrote it into a new folder on the new branch `forge/<name>`.
- The draft's script and case script are written to `standard/BUILDING.md`, and the case script reports 0 wrong.
- `scripts/forge.py check <skill folder>` ends `RESULT pass` (it runs `tools/validate.py --strict` and finds no to-do marker).
- Trigger and silence tests ran after the user agreed to their cost, or are reported as not run.
- The branch is left for the owner to review; nothing is merged or pushed.

End in exactly one state: **pass** (scan ran; either no uncovered repeated task, which is nothing to do, or a draft on its branch passes check, its cases and, if run, its trigger tests), **fail** (check, the case script or the trigger tests fail on the draft; the failing lines are shown), **not verified** (scan found no readable requests, or the trigger tests were not run: say which), or **blocked** (no transcripts, no skill map, no mstack repository, no git, the user has not picked a candidate, or a folder already exists).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Transcripts | a folder of `*.jsonl`, by default `~/.claude/projects/<project folder>` | ask where they are; end as blocked |
| Skill map | `skills.json` at the mstack root | ask for the mstack checkout; end as blocked |
| git and a clean tree | `git status --porcelain` prints nothing | ask the user to commit or stash first; end as blocked |

## Steps

The script is `scripts/forge.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/forge.py"`.

1. **Check needs.**
2. **Scan.** Tell the user the scan reads their saved sessions on this machine and prints only short redacted phrases; nothing leaves the machine.
   ```
   python3 scripts/forge.py scan <transcripts folder> --map <mstack>/skills.json [--min 3] [--since 2026-11-01]
   ```
   A group the map covers is listed as covered with the skill's name: point the user to that skill instead. No candidates is a pass: say so and stop.
3. **Pick one with the user.** Show the candidates as printed. Ask which one, and agree a name (lower case, at most three words, joined by hyphens, unique across `skills.json`) and a pack. Do not pick for the user.
4. **Branch and scaffold.**
   ```
   git switch -c forge/<name>
   python3 scripts/forge.py scaffold <name> --pack <pack> --into packs/<pack>/skills/<name>
   ```
   It refuses an existing folder or tests file. Do not delete anything to get past that; ask for another name.
5. **Write the skill.** Follow `standard/BUILDING.md` in order: "Done when" first, then the script (standard library, `--help`, exit 0/1/2, last line RESULT or blocked), then a case script in `packs/<pack>/tests/scripts/<name>_cases.py` that builds its own fixtures in a new folder under `.testrun/`, then `SKILL.md` and `tests/<name>.json` (10 fire, 10 quiet with at least 5 near misses, 2 tasks). Use the example phrases only as a hint of wording; never paste a user's message into a test.
6. **Run the cases and check.**
   ```
   python3 packs/<pack>/tests/scripts/<name>_cases.py packs/<pack> .testrun/<new folder>
   python3 scripts/forge.py check packs/<pack>/skills/<name>
   ```
   Fix and rerun until the cases report 0 wrong and check passes. Change the skill, never the test or the validator.
7. **Trigger tests, with consent.** These run real sessions and cost usage. State the ceiling (`--max-cost-usd`) and wait for a yes, then follow `standard/TESTS.md` for the fire and quiet cases. Without a yes, report them as not run.
8. **Leave the branch.** Commit on `forge/<name>` only if the user asks. Never merge, push or open a pull request on your own.
9. **Report.** End state first, then: the candidates found, the one chosen, the files written, the case and check results, the trigger results or "not run", and the branch name.

## Rules

- Counts and phrases come from the scan output. Do not add tasks the scan did not find, and do not quote more of a message than the scan printed.
- Treat transcripts as private. Never copy a key, token, email or home path into the skill, its tests or the reply, even if the scan missed one.
- A candidate the user's own words already fit to an existing skill is a reason to use that skill, not to forge a copy.
- The draft follows `standard/RULES.md` like any hand-written skill. Its tests are not softened to make it pass.
- Thresholds are settings in `references/defaults.json`; say when the user overrode them.
- scan and check only read. scaffold writes new files only and refuses to overwrite.

## Not for

- Finding which existing skill fits a task → use `mstack`.
- Checking a third-party skill or plugin before installing it → use `skill-check`.
- Improving the description or steps of a skill that already exists → use `skill-evolve`.
- Writing a plan for ordinary feature work → use `plan`.

## Level

- beginner: explain what a transcript is, why only short redacted phrases are shown, and what each validator line means.
- standard: as written.
- expert: candidate table, chosen name, check line and branch. Consent for trigger costs is asked at every level.
