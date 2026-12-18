---
name: haccp-log-check
description: Checks HACCP monitoring logs (CSV) against the plan's CCP limits and frequency: out-of-limit readings lacking a corrective action or verifier signature, missed checks, CCPs never logged. Use when someone asks "check our HACCP logs before the audit", "are the cooking temperature records complete", "did anyone miss a CCP check this week", or a deviation needs signing off. Not regulatory advice. Not for fridge, freezer or shipment temperature logger data (use cold-chain-check) or plain data rules on any CSV (use data-check).
license: MIT
metadata:
  pack: food
  version: 0.7.0
  needs: python3
---

# HACCP log check

Produces, for a HACCP monitoring log and its plan, every reading outside its limit that lacks a corrective action or a verification signature, every gap longer than the planned monitoring frequency, and every CCP in the plan with no readings.

## Done when

- `scripts/haccp_log_check.py` ran on the plan and the log the user gave, and its RESULT line is reported as it printed it.
- Each FAIL is named with its CCP, time and what is missing (corrective action, verification signature, a check in the gap).
- Out-of-limit readings that have both a corrective action and a verifier are listed as handled deviations, not hidden.
- Readings the script could not check (a CCP not in the plan, an unreadable value or time, another unit) are listed as not verified, not counted as fine.

End in exactly one state: **pass** (every reading in limit or handled, no missed checks, every CCP logged), **fail** (an unhandled deviation, a missed check, a CCP with no readings), **not verified** (name the readings or CCPs and why), or **blocked** (no plan, no readings, columns the script cannot map).

Rule set: the user's own HACCP plan, read as HACCP principles 4 to 6 (monitoring, corrective action, verification) from the Codex Alimentarius General Principles of Food Hygiene, CXC 1-1969, revision 2020, as recorded in `references/plan-example.json` (not re-read from the source; `verified: false`). The script checks the log against the limits the plan states; it does not say whether those limits are right for the food or meet a local law. This is not regulatory or food-safety advice; the HACCP team leader or another qualified person signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The log | a CSV with one row per reading: CCP, time, value, and where kept: initials, corrective action, verified by, batch | ask for an export; end as blocked |
| The plan | a JSON file with each CCP's limit (min, max or accepted results) and frequency in minutes | ask for the plan's limits and frequencies and write them in the format of `references/plan-example.json`; end as blocked until the user confirms them |

A spreadsheet (.xlsx) or a paper log is not read directly: export or type it to CSV first.

## Steps

The script is `scripts/haccp_log_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/haccp_log_check.py"`.

1. **Check needs.** Find the log and the plan. Read the log's header row; do not read every reading by hand.
2. **Get the plan as JSON.** If the user has it only as a document, copy each CCP's limits and frequency into a new plan file in the format of `references/plan-example.json`, show it, and wait for the user to confirm the numbers. Never take limits from the example file or from memory.
3. **Run the check.**
   ```
   python3 scripts/haccp_log_check.py plan.json log.csv [--grace 10] [--report haccp-report.json]
   ```
   - `--grace` allows minutes beyond the planned frequency when the plan gives no `grace_minutes`; the default is 0 (`references/defaults.json`).
   - Readings are grouped by a batch, lot or shift column when there is one, otherwise by day, so the time between shifts is not a missed check.
   - `--report` writes the findings to a new JSON file and refuses to overwrite one.
4. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map ccp="Control point" --map timestamp="When"`, and run again. Say which mapping was used.
5. **Report.** End state first. Then each FAIL with CCP, time and what is missing, the NOT VERIFIED items, the handled deviations and warnings (no monitor initials). Close with the sign-off line from the rule set above.

## Rules

- Report the script's findings. Do not judge a reading in or out of limit by eye.
- Never edit the log or add a signature, action or reading to it. A missing record is the user's to complete in their own system, dated when it is written.
- A handled deviation is not a failure of the check, but it is listed: the auditor will ask about it.
- A unit that differs from the plan stays not verified. Do not convert °F to °C in the reply.
- Whether a limit or a frequency is adequate is the HACCP team's decision; say so if asked, without proposing numbers.

## Not for

- Temperature logger data for fridges, freezers or shipments: time out of range, excursions, logger gaps → use `cold-chain-check`.
- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- Writing or validating a HACCP plan, hazard analysis or choosing limits.
- Legal or regulatory advice on food law.

## Level

- beginner: explain what a CCP, a critical limit, a corrective action and verification are, in one line each, before the findings.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
