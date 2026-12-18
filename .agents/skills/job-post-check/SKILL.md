---
name: job-post-check
description: Checks job posts for a pay range where a listed place expects one, separate required and nice-to-have lists, a location and work-mode line, and biased words from an editable list. Use when someone asks "is this job ad ready to publish", "does our posting need a salary range", "any age, gender-coded or ableist wording in this job description", or before a role goes live. Not for interview questions (use interview-kit-check), offer letters (use offer-check) or social posts (use post-check).
license: MIT
metadata:
  pack: people
  version: 0.7.0
  needs: python3
---

# Job post check

Produces, for each job post, the missing location or work-mode line, required lists that mix in nice-to-haves, a missing or broken pay range where one is expected, and every listed exclusionary word with its line.

## Done when

- `scripts/job_post_check.py` ran on every post the user gave, and its RESULT line is reported as it printed it.
- Each FAIL is named with its post, line and the word or rule it broke.
- Posts or pay rules the script could not judge are listed as not verified, not counted as fine.
- The reply names the places file and word file used and says both are example lists unless the user gave their own.

End in exactly one state: **pass** (all lines present, lists apart, pay range where expected, no fail-level words), **fail** (a missing line, a mixed or empty required list, no range or a broken one where expected, a fail-level word), **not verified** (a range with no currency, no location so the pay rule cannot be matched, an unreadable file), or **blocked** (no posts, a bad places or word file, an unknown `--jurisdiction`).

Rule set: the pay rule uses `references/pay-transparency.json`, a small example list of four US places dated 2026-12-10 and not checked against the statutes; laws change and also depend on employer size and remote hiring. This is a text check, not legal advice. A qualified person (an employment lawyer or HR compliance lead) signs off on whether a post meets the law where it runs.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The posts | a .md or .txt file, or a folder of them | ask for the text; a Word or HTML post is saved as .txt or .md first; end as blocked |
| Places list | the user's own file for `--places`, or the example in `references/` | say the example was used and is not complete |

## Steps

The script is `scripts/job_post_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/job_post_check.py"`.

1. **Check needs.** Find the post file or folder. Ask whether the company has its own list of places that expect a pay range and its own word list.
2. **Run the check.**
   ```
   python3 scripts/job_post_check.py <post.md | folder> [--places places.json] [--words words.json] [--jurisdiction US-CO] [--require-salary] [--out report.json]
   ```
   - `--jurisdiction` covers a remote role that can be filled from a listed place even when the location line does not name it.
   - `--require-salary` expects a range whatever the location (a company policy).
   - `--out` writes a JSON report to a new file and refuses an existing one.
3. **If a location line was missed.** The script looks for lines such as `Location:`, `Work mode:` or `Workplace:`. If the post words them differently, say so and let the user add the line; do not edit the post yourself.
4. **Report.** End state first. Then per post: each FAIL with its line, NOT VERIFIED items, WARN lines (soft words such as "rockstar", a very wide range, a remote role with no range), and which places and word files were used.

## Rules

- Report the script's findings. Do not add or drop a word finding by your own taste; a word the team wants flagged goes into their word file.
- Never edit the post. Suggested wording comes from the word file and is the user's to apply.
- A range with no currency stays not verified. Do not guess the currency.
- Do not state that a place has, or has no, pay transparency law beyond what the places file says.
- A warning is information. Only fail-level words and missing or broken parts fail the check.

## Not for

- Interview questions and rubrics for the role → use `interview-kit-check`.
- An offer letter's salary against the approved band → use `offer-check`.
- A day-one onboarding checklist → use `onboarding-check`.
- A social post announcing the role → use `post-check`.
- General proofreading of the post → use `copyedit`.

## Level

- beginner: explain why a nice-to-have in the required list puts some people off applying, and what a pay range rule asks for.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and RESULT lines only. Every check runs at every level.
