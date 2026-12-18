---
name: reply-check
description: Checks saved support replies and macros for placeholders left in ([CUSTOMER NAME], XXX) and promises past your policy file. Use when asked "check our macros before rollout", "do any canned replies promise more than policy", "any placeholders left in these templates". It flags refund days, delivery times, discounts, credits over the limit and banned phrases. Not for sales email sequences (use outreach-check), marketing claims (use claim-check) or help articles (use help-docs-check).
license: MIT
metadata:
  pack: support
  version: 0.7.0
  needs: python3
---

# Reply check

Produces, for a set of saved support replies, every fill-in placeholder left in and every promise that goes past the support policy, each named with the reply and the sentence.

## Done when

- `scripts/reply_check.py` ran on every reply the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with the reply, the sentence or token, and the policy limit it breaks.
- Replies that make a promise the policy has no rule for (no refund limit, an amount in another currency) are listed as not verified, not counted as fine.
- The reply to the user says the check compares wording with the numbers in their policy file only.

End in exactly one state: **pass** (no placeholders, every promise inside policy), **fail** (a placeholder, a refund window, delivery time, discount or credit outside policy, a banned phrase), **not verified** (name the replies and the rule that was missing), or **blocked** (no replies found, a policy file that cannot be read, a CSV with no text column).

Refund and consumer rights differ by country. This checks replies against the user's own policy numbers, not against any law, and it is not legal advice; a qualified person signs off on the policy itself.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The replies | a folder of .txt, .md or .html files, or a .csv or .json export from the help desk | ask for an export; end as blocked |
| A policy file | JSON with the limits (see `references/policy-example.json`) | placeholders are still checked; every promise is not verified. Ask for the limits |

## Steps

The script is `scripts/reply_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/reply_check.py"`.

1. **Check needs.** Find the replies and the policy. For a CSV, read the header row only; do not open every reply by hand.
2. **Run the check.**
   ```
   python3 scripts/reply_check.py <replies folder | macros.csv | macros.json> --policy policy.json [--allow field] [--out report.json]
   ```
   - Merge fields the help desk fills on send (for example `{{ticket.requester.first_name}}`) go in the policy's `allowed_fields` or `--allow`. Ask the user which fields their tool fills; do not guess.
   - `references/policy-example.json` shows the format. Its numbers are made up; the user's own policy file is the one to use.
   - `--out` writes a JSON report to a new file and refuses to overwrite one.
3. **If blocked.** The script prints why: the columns it saw, or the policy problem. Fix the input path or ask the user for the policy, and run again.
4. **Report.** End state first. Then each FAIL with the reply name and the sentence, the NOT VERIFIED items with the rule that is missing, and the count of clean replies.

## Rules

- Report the script's findings. Do not rewrite the replies in the report unless the user asks for wording.
- Never edit the saved replies. Changes are the user's to make in their help desk.
- A merge field not on the allowed list is a finding until the user says their tool fills it.
- A promise with no rule in the policy stays not verified. Do not invent a limit.
- Tone and friendliness are taste: mention them only as a suggestion, never as a failure.

## Not for

- Sales emails and sequences with merge fields → use `outreach-check`.
- Claims and statistics in marketing copy → use `claim-check`.
- Help-centre articles against the product → use `help-docs-check`.
- Sorting tickets or SLA breaches → use `ticket-triage`.
- Interface wording and button labels → use `ui-copy`.

## Level

- beginner: explain the difference between a merge field the help desk fills and a fill-in left for the agent, and why a refund window in a macro is a promise.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
