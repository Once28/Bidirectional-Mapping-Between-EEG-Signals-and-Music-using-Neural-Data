---
name: retention-check
description: Lists records kept past their retention period and not on legal hold, types the schedule lacks and holds with no reason, from an inventory CSV and a retention schedule JSON. Use when someone asks "which records are we keeping too long", "what is due for destruction", "check the file plan against the retention schedule" or prepares a disposal review. Not for plain data rules on any CSV (use data-check) or deleting the files (use safe-delete).
license: MIT
metadata:
  pack: public
  version: 0.7.0
  needs: python3
---

# Retention check

Produces, for a records inventory, the records whose retention period has ended and that are not on legal hold (with the disposition the schedule names), the records whose type has no rule in the schedule, and the legal holds that give no reason.

## Done when

- `scripts/retention_check.py` ran on the whole inventory with the user's schedule, and its RESULT line is reported as it printed it.
- The schedule's name and version, as the script printed them, are in the reply.
- Each record due for review is named with its id, type, the date its retention ended and the disposition.
- Unknown types and holds without a reason are named by record id.
- Records the script could not date or whose hold value it could not read are listed as not verified, not counted as fine.

End in exactly one state: **pass** (no record past retention without a hold, every type known, every hold has a reason), **fail** (any of those found), **not verified** (name the records and what could not be checked), or **blocked** (no inventory, no schedule, columns the script cannot map).

The check is date arithmetic against the schedule the user gives: their organisation's approved schedule, or a published one such as a national archive's general schedule, named by its title and version. It does not know whether that schedule is the current legal one for the user's jurisdiction. It is not legal advice; a records manager or counsel signs off before anything is destroyed or transferred.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The inventory | a CSV with one row per record: id, record type, created date, last action date, legal hold, hold reason | ask for an export from the records system; end as blocked |
| The schedule | a JSON file of series with retention period, trigger, cutoff and disposition | ask for it; `references/example-schedule.json` shows the format with made-up series; end as blocked |

A schedule kept as a PDF or a spreadsheet is turned into the JSON format first, with the user checking each period; say which entries were typed in.

## Steps

The script is `scripts/retention_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/retention_check.py"`.

1. **Check needs.** Find the inventory and the schedule. Read the inventory's header row and the schedule's name, version and series codes; do not read every record by hand.
2. **Run the check.**
   ```
   python3 scripts/retention_check.py <inventory.csv> --schedule <schedule.json> [--as-of YYYY-MM-DD] [--soon 90] [--out review.csv]
   ```
   - `--as-of` is the date of the review; the default is today. Say which date was used.
   - `--out` writes the records due for review to a new CSV for the records manager; it refuses to overwrite.
   - `--date-format` reads dates that are not YYYY-MM-DD, for example `--date-format %d/%m/%Y`.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map record_id="File code" --map hold="On hold"`, and run again. Say which mapping was used.
4. **Report.** End state first, then the schedule name and version and the as-of date. Then each FAIL with the record id, the NOT VERIFIED items, warnings (duplicate ids, last action before creation, an unusable schedule entry) and the INFO lines (records kept by a hold, records due soon).

## Rules

- Report the script's dates. Do not work out a retention end date by eye.
- Never delete, move or edit a record or the inventory. The due list goes to the person who approves disposal.
- A record on legal hold is never put on the due list, whatever its age. A hold with no reason is still a hold; report it as a finding.
- A type the schedule does not list stays a finding. Do not guess which series it belongs to.
- A record with no trigger date stays not verified; do not take another date in its place.
- When the schedule file has no name or version, say so: the result cannot be traced to a schedule.

## Not for

- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- Removing files once disposal is approved → use `safe-delete` for files the user owns; records systems have their own disposal workflow.
- Whether a privacy policy matches what an app collects → use `privacy-match`.
- Plain-language level of public text → use `reading-level`; accessibility conformance reports → use `acr-check`.

## Level

- beginner: explain trigger, cutoff and disposition, and why a hold stops disposal.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines, the schedule line and the RESULT line. Every check runs at every level.
