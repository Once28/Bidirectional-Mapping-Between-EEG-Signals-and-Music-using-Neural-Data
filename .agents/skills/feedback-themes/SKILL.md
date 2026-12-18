---
name: feedback-themes
description: Counts feedback from tickets, reviews and surveys into themes from an editable keyword map, with verbatim quotes, unthemed rows listed and change against last period. Use when someone asks "what are customers complaining about most", "group this feedback into themes", "what went up since last month" or has a CSV or JSON export of comments to sum up. Not for tagging tickets by urgency or SLA (use ticket-triage) or interview transcripts (use research-synthesis).
license: MIT
metadata:
  pack: support
  version: 0.7.0
  needs: python3
---

# Feedback themes

Produces, for a set of feedback rows, a count and share per theme from the user's keyword map, up to three verbatim quotes per theme with their row ids, the rows that match no theme, and the change per theme against a previous period.

## Done when

- `scripts/feedback_themes.py` ran on the feedback the user gave, and its RESULT line is reported as it printed it.
- Every theme count, share and change in the reply comes from the script's output, not from reading rows by eye.
- The unthemed rows are counted and named by id, not left out of the summary.
- Rows the script could not theme (no text, a date it could not read) are listed as not verified.
- The reply says which theme map was used; if it was the example map in `references/`, it says the counts are only a first pass.

End in exactly one state: **pass** (the map covers the feedback; RISE themes are listed as information), **fail** (unthemed rows above the limit, a keyword in two themes, one id with two different texts, or a RISE when the user asked for `--fail-on-rise`), **not verified** (name the rows or the period that could not be checked), or **blocked** (no file, no rows, no text column, no usable theme map).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The feedback | a .csv, .json (list or `{"rows": [...]}`) or .jsonl export with one row per comment | ask for an export; end as blocked |
| A theme map | the user's JSON map; `references/theme-map.json` shows the format | without one the script uses the made-up example and says so; offer to draft a map from the unthemed rows for the user to approve |
| A previous period | a second export, or a date column for `--prev-since`/`--prev-until` | without it there is no change report; say so |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/feedback_themes.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/feedback_themes.py"`.

1. **Check needs.** Find the feedback file and any theme map. Read the header row only; do not read every comment by hand.
2. **Run the grouping.**
   ```
   python3 scripts/feedback_themes.py <feedback.csv|.json|.jsonl> --themes themes.json [--previous last.csv]
   ```
   - One file with both periods: `--since 2026-11-01 --until 2026-11-30 --prev-since 2026-10-01 --prev-until 2026-10-31`.
   - Keywords match whole words, case ignored; `refund*` matches refund, refunds, refunded. `exclude` phrases keep a row out of a theme.
   - Limits (unthemed share 20%, RISE at +10 points with at least 3 rows) come from `references/limits.json`; `--max-unthemed`, `--rise-points` and `--min-count` change them.
   - `--out report.json` writes the counts and row ids to a new file; it refuses to overwrite.
3. **If blocked on columns.** The script prints the columns it saw. Run again with `--text-column`, `--id-column` or `--date-column`, and say which was used.
4. **If unthemed rows fail the run.** Read the listed unthemed rows, propose new themes or keywords to the user as a change to their map file, and run again only after they agree. Do not edit the map silently.
5. **Report.** End state first. Then the themes by count with their quotes, the unthemed count and ids, the changes (NEW, GONE, RISE), and every NOT VERIFIED and WARN line.

## Rules

- Quotes are the script's verbatim quotes with row ids. Do not paraphrase a quote or invent one.
- A count is keyword matching, not sentiment or meaning. Say so when a theme's quotes show it caught the wrong rows, and suggest an `exclude` phrase.
- A RISE is a change in share between two periods, not proof of a trend; small periods swing. Give both counts.
- Never edit the feedback export or the user's theme map without asking.
- Feedback can hold customer names and emails. Quote only what the report needs; do not copy contact details into the reply.

## Not for

- Tagging tickets by type and urgency, or SLA breaches → use `ticket-triage`.
- Themes from interview transcripts or research notes, with quotes checked against the source line → use `research-synthesis`.
- Checking help articles or saved replies → use `help-docs-check` or `reply-check`.
- Describing what columns a dataset has → use `data-profile`.

## Level

- beginner: explain what a theme map is, why unthemed rows matter, and why a share change on a few rows is weak evidence.
- standard: as written.
- expert: the theme table, unthemed ids, changes, and the RESULT line. Every check runs at every level.
