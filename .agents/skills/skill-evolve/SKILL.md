---
name: skill-evolve
description: Improves one mstack skill from its own failed tests under a ratchet. It makes one change to SKILL.md on a new branch and keeps it only if a rerun shows a score rose and none dropped. Use when a skill misses prompts it should catch, starts on the wrong ones or loses its benefit tasks, or someone asks to tune, fix or evolve a skill from its test results. Not for auditing a third-party skill (use skill-check), gating a model or prompt change on an eval (use eval-gate) or proving a test catches a bug (use prove-test).
license: MIT
metadata:
  pack: evolve
  version: 0.7.0
  needs: python3, git, claude CLI (for the reruns)
---

# Skill evolve

Produces one branch `evolve/<skill>-<date>` with a single change to one skill's SKILL.md, plus a test report that says whether the change is kept: scores before, scores after, and the ratchet verdict from a script.

Nothing merges here. The owner reads the report and merges the branch, or deletes it.

## Done when

- `scripts/evolve.py baseline` wrote a new baseline file and printed the failing cases with their grader explanations.
- The change is on its own branch, and `scripts/evolve.py guard` passed: the diff (commits, staged, unstaged and untracked files) touches only the skill's SKILL.md and prose .md files in its references/ that its scripts do not name, and none of them is a symbolic link.
- `python3 tools/validate.py --strict` shows `ok` for the skill.
- The skill's own fire, quiet and task tests ran again after the change, and `scripts/evolve.py compare` gave the verdict the reply quotes.

End in exactly one state: **pass** (compare passed: at least one score rose and none dropped; the branch is ready for the owner), **fail** (a score dropped, none rose, guard found a change outside the skill, or the validator failed; the output is shown and the branch is left for the owner to delete), **not verified** (the rerun was partial, skipped or cut short by the cost ceiling; the change is unproven and is not called an improvement), or **blocked** (no results entry, a dirty working tree, git or the claude CLI missing, or no yes to the cost of the rerun). A skill with nothing failing is a pass with that reason.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| git, and the mstack repository | `git -C <repo> rev-parse --show-toplevel` | end as blocked |
| A clean working tree | `git status --porcelain` prints nothing | ask the user to commit or stash their work; end as blocked |
| The skill's results entry | `packs/<pack>/tests/results.json` has the skill | run its tests first (see standard/TESTS.md); end as blocked |
| claude CLI for the reruns | `claude --version` | the change can still be drafted and guarded; end as not verified |

## Steps

The script is `scripts/evolve.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/evolve.py"`. Run every command from the repository root.

1. **Check needs.** Note the current branch as `<base>`.
2. **Baseline.** Pass the saved eval output for this skill (the newest `packs/<pack>/evals/results/*/aggregate-result.json` files whose cases start with `<skill>.`):
   ```
   python3 scripts/evolve.py baseline packs/<pack>/skills/<skill> --results packs/<pack>/tests/results.json --evals <files>
   ```
   It writes `.mstack/evolve/<skill>-baseline-<date>.json` and refuses to overwrite. If it reports nothing failing, stop with pass.
3. **Branch.** `git switch -c evolve/<skill>-<YYYY-MM-DD>`.
4. **Propose one change.** Read the failing cases the baseline printed and the skill's SKILL.md. Draft ONE change aimed at them: the description (missed fire prompts, wrong quiet starts) or the Steps (failed task graders). Edit only that skill's SKILL.md, or a prose file in its references/. Show the user the change as a diff and the cases it is meant to fix.
5. **Guard.**
   ```
   python3 scripts/evolve.py guard . --base <base>
   ```
   On fail, undo the edit (`git checkout <base> -- <path>`), and end as fail.
6. **Validate.** `python3 tools/validate.py --strict` shows `ok <pack>/<skill>`. On a failure, revise the same change once; if it still fails, end as fail.
7. **Ask before the rerun.** The baseline printed what this skill's saved runs cost. Tell the user that figure and the ceilings below, and wait for a yes. No yes: end as blocked.
8. **Rerun the skill's own tests**, with the same settings the baseline used:
   ```
   python3 tools/build_evals.py <pack>
   claude plugin eval packs/<pack> --case '<skill>.fire.*'  --ablation none --runs 1 --max-cost-usd 5 --trust-plugin --no-publish --json .mstack/evolve/after-fire.json
   claude plugin eval packs/<pack> --case '<skill>.quiet.*' --ablation none --runs 1 --max-cost-usd 5 --trust-plugin --no-publish --json .mstack/evolve/after-quiet.json
   claude plugin eval packs/<pack> --case '<skill>.task.*' --runs 3 --scaffold --max-cost-usd 10 --trust-plugin --no-publish --json .mstack/evolve/after-task.json
   ```
   Use `--runs` equal to the baseline's runs; compare ends not verified when the rerun used fewer. Do not use `tools/run_triggers.sh` or `tools/record_results.py` here: they write results.json, which this skill leaves alone.
9. **Measure and compare.**
   ```
   python3 scripts/evolve.py measure packs/<pack>/skills/<skill> --evals .mstack/evolve/after-*.json
   python3 scripts/evolve.py compare .mstack/evolve/<skill>-baseline-<date>.json .mstack/evolve/<skill>-after-<date>.json
   ```
10. **Commit and report.** On pass, commit the change on the branch with the compare table in the message. On fail, leave the branch uncommitted for the owner. Report the end state first, then the change, the cases it aimed at, the compare table and the rollback command.

## Rollback

The change lives only on its branch. To drop it: `git switch <base> && git branch -D evolve/<skill>-<YYYY-MM-DD>`. Tell the user this deletes the branch and its commit, and run it only on their yes.

## Rules

- One change per branch. Several edits at once make the result impossible to attribute.
- Never edit tests/, fixtures, graders, evals/, results.json, tools/ (the validator included), hooks, the skill's scripts or other skills. A change that needs one of those is a proposal for the owner, written in the report, not made.
- Do not paste fire prompts into the description word for word. Describe the kind of request; a copied prompt passes its own test and teaches nothing.
- Quote compare's verdict. A score that looks better by eye but is not verified stays not verified.
- The rerun costs real usage. State the cost and ceilings first and wait for a yes every time.
- Nothing merges. The owner merges or deletes the branch.

## Not for

- Reading a third-party skill for safety before installing it → use `skill-check`.
- Deciding whether a model, prompt or agent change is safe to ship on an eval set → use `eval-gate`.
- Showing a test fails when the code under test is broken → use `prove-test`.
- Writing a brand-new skill from scratch → follow `standard/BUILDING.md`.

## Level

- beginner: explain fire, quiet and task cases, what a ratchet is, and why one change at a time.
- standard: as written.
- expert: the failing cases, the diff, the compare table and the RESULT line. Guard, validate, the cost question and the rerun happen at every level.
