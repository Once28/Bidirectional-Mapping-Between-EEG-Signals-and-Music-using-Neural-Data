---
name: meeting-actions
description: Pulls action items out of Markdown meeting notes and lists the open ones with no owner, no real due date, or a due date already past, and counts items carried over between meetings still open. Use when someone asks "who owns what from these meeting notes", "which actions are overdue", "what keeps coming back every week", or before a follow-up meeting. Not for goals and key results (use okr-check), the weekly company report (use weekly-report) or writing a session handoff (use handoff).
license: MIT
metadata:
  pack: company
  version: 0.7.0
  needs: python3
---

# Meeting actions

Produces, from a set of Markdown meeting notes, every open action item that has no owner, no calendar due date or a due date before the as-of date, and every open item repeated across meetings with how many meetings it has appeared in.

## Done when

- `scripts/meeting_actions.py` ran on every notes file the user gave, with an `--as-of` date, and its RESULT line is reported as printed.
- Each finding is named with its file, line and the item text; overdue items with their due date and days late.
- Items repeated across meetings are listed with the meeting dates; open in 3 or more meetings fails, in 2 is a warning.
- Meetings with no date and due dates that are not real days are listed as not verified, not counted as fine.

End in exactly one state: **pass** (every open item has an owner and a due date, none overdue, none carried over 3+ meetings), **fail** (an item with no owner, no due date or a vague one such as "next week", overdue, or open in 3+ meetings), **not verified** (name the meetings or items that could not be checked, or say no action items matched), or **blocked** (no notes found, a path that does not exist, a bad `--as-of`).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The notes | `.md` files, a folder of them, or one running file with a dated heading per meeting | ask for an export; end as blocked |
| The as-of date | the user's "today", or the date of the next meeting | without `--as-of` the script uses today and prints so |

Notes in Google Docs, Notion or Word: export to Markdown first. The script does not read .docx or links.

## Steps

The script is `scripts/meeting_actions.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/meeting_actions.py"`.

1. **Check needs.** Find the notes. Read one file to see how actions are written; do not read every file by hand.
2. **Run the check.**
   ```
   python3 scripts/meeting_actions.py <notes folder | files...> --as-of YYYY-MM-DD [--repeat-limit 3] [--out .mstack/actions.csv]
   ```
   - Items are task boxes (`- [ ]`), `Action:` / `TODO:` / `AI:` lines, or bullets under a heading such as "Action items" or "Next steps". Owners are `@handle`, `owner: Name`, or "Name to ...". Due dates are `due YYYY-MM-DD` or `by YYYY-MM-DD`.
   - Headings, vague due words, done words and the repeat limit are in `references/patterns.json`; all are example defaults the team can change.
   - `--out` writes a CSV of every item to a new file and refuses to overwrite.
3. **If not verified because no items matched.** Show the user one line from their notes and ask how actions are marked. Do not invent items from the prose.
4. **Report.** End state first. Then each FAIL with file, line and item, the NOT VERIFIED lines, and the WARN lines (repeats in 2 meetings, due dates set before their own meeting).

## Rules

- Report the script's findings. Do not add owners or dates the notes do not contain, and do not guess who "we" is.
- Never edit the notes. Assigning owners and dates is the team's job.
- A due word such as "Friday" or "ASAP" is not a due date: report it as missing, quoting the word.
- An item ticked done in a later meeting closes its earlier copies; say so if the user asks why it is not listed.
- The repeat match is on the item's text; if two different items were merged or one item was split, say which lines and let the user decide.

## Not for

- Goals and key results with targets and progress → use `okr-check`.
- A weekly report tied to its source files → use `weekly-report`.
- Writing a session handoff or next-steps file → use `handoff`.
- Turning interview notes into findings → use `research-synthesis`.

## Level

- beginner: explain why an item carried over many meetings is a signal (no owner, too big, or blocked) and how to write an owner and date in the notes.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and RESULT lines only. Every check runs at every level.
