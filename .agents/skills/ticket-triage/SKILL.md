---
name: ticket-triage
description: Tags tickets from a CSV or JSON export by type and urgency with keyword rules, lists SLA breaches against first-response and resolution targets per priority, and counts repeat issues. Use when someone asks "which tickets broke our SLA", "triage this ticket export", "who keeps coming back with the same problem", or wants a helpdesk backlog sorted before a support review. Not for grouping feedback into themes (use feedback-themes) or checking saved replies (use reply-check).
license: MIT
metadata:
  pack: support
  version: 0.7.0
  needs: python3
---

# Ticket triage

Produces, for a ticket export, each ticket's type and urgent words, every first-response and resolution breach with the hours taken and the target, urgent tickets filed at too low a priority, and the repeat issues with their ticket ids.

## Done when

- `scripts/ticket_triage.py` ran on the export the user gave, and its RESULT line is reported as it printed it.
- Each breach is named with its ticket id, the hours taken, the target and the priority.
- Tickets whose SLA could not be measured (no priority, a priority with no target, an unreadable or impossible time) are listed as not verified, not counted as within target.
- The reply says which rules file was used, and that the clock is calendar hours with business hours and paused time not modelled.

End in exactly one state: **pass** (no breach and no under-prioritised ticket), **fail** (a first-response or resolution breach, or a ticket with urgent words below the minimum priority), **not verified** (name the tickets and what could not be measured), or **blocked** (no export, no tickets, columns the script cannot map, a bad rules file).

Repeat issues and untagged tickets are information. They are counted and listed; they do not fail the check.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| A ticket export | a .csv or .json file with an id, a created time and a subject or body | ask for an export from the helpdesk; end as blocked |
| SLA targets and categories | the user's own rules file, or their targets stated in the request | the shipped example rules run, and the result says they are examples |

## Steps

The script is `scripts/ticket_triage.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/ticket_triage.py"`.

1. **Check needs.** Find the export. Read its header row or first object; do not read every ticket by hand.
2. **Pick the rules.** `references/triage-rules.json` is a small made-up example set: types with keywords, urgent words with a minimum priority, and first-response and resolution hours per priority. If the user states different targets or categories, copy that file to a new file in their project (for example `.mstack/triage-rules.json`), change the values, and pass it with `--rules`. Never edit the shipped file.
3. **Run the check.**
   ```
   python3 scripts/ticket_triage.py <tickets.csv | tickets.json> [--rules rules.json] [--as-of "YYYY-MM-DD HH:MM"] [--out tagged.csv]
   ```
   - Open tickets are measured to `--as-of`, or to the latest time in the file when it is left out. Say which.
   - `--out` writes each ticket's tags and hours to a new CSV; it refuses to overwrite.
   - `--repeat-min` sets how many tickets with the same subject count as a repeat (default 2).
4. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map id="Case #" --map created="Opened On"`, and run again. Say which mapping was used.
5. **Report.** End state first. Then each FAIL with ticket id, hours and target; the NOT VERIFIED tickets; the counts by type; the REPEAT lines; untagged tickets.

## Rules

- Report the script's hours and counts. Do not work out a breach by eye or round one away.
- Never edit the export. Re-tagging or changing a priority is the user's call, in their helpdesk.
- A breach found with the example targets is a breach of the example, not of the user's SLA: say so until they give their own targets.
- A ticket with no priority stays not verified. Do not guess one from its text.
- Keyword tags are a first sort, not a reading of the ticket. A ticket matched to the wrong type is fixed in the rules file, not in the reply.

## Not for

- Grouping tickets, reviews and survey answers into counted themes with quotes → use `feedback-themes`.
- Checking saved replies for placeholders or promises outside policy → use `reply-check`.
- Checking help articles against the product → use `help-docs-check`.
- Plain rules on any CSV (not null, unique, ranges) → use `data-check`.
- Replying to customers or changing tickets in the helpdesk.

## Level

- beginner: explain first-response time against resolution time, and why an open ticket can already be a breach.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and REPEAT lines and the RESULT line. Every check runs at every level.
