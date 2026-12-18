---
name: utm-check
description: Checks UTM tags on campaign links in a CSV or documents: source, medium and campaign present, values from an allowed list in one casing, no parameter twice, each campaign spelled one way. Use when someone asks "are my UTM links right", "check the tracking links before launch", or a campaign shows up as several rows in analytics. Not for broken links on a site (use link-check), tags that fire before consent (use consent-tracking-check) or ad spend against invoices (use ad-spend-reconcile).
license: MIT
metadata:
  pack: adtech
  version: 0.7.0
  needs: python3
---

# UTM check

Produces, for a set of campaign links, every link with a missing, empty, repeated, wrongly cased or not-allowed UTM value, and every source, medium or campaign that is spelled more than one way across the set.

## Done when

- `scripts/utm_check.py` ran on every file the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its file and line and the parameter at fault.
- Each spelling split is named with all its spellings (for example `spring_sale`, `Spring-Sale`).
- If no allowed list was given, the reply says the allowed-values check did not run.

End in exactly one state: **pass** (all tagged links complete, cased and spelled one way, values allowed), **fail** (a missing or empty parameter, a parameter given twice, wrong casing, a value not on the list, one value spelled two ways), **not verified** (no allowed list, or cells that are not links; name them), or **blocked** (path missing, no links found, no link column, unreadable rules file).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The links | a CSV with a link column, or .md .txt .html documents, or a folder of them | ask for an export; end as blocked |
| An allowed list | the user's naming plan as a rules JSON | without it the allowed-values check is not verified; ask for it |

A spreadsheet (.xlsx) or a PDF is not read: export the sheet to CSV or the copy to text first.

## Steps

The script is `scripts/utm_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/utm_check.py"`.

1. **Check needs.** Find the link file or folder. Read the CSV header row; do not open every link by hand. Ask whether the team has a naming plan (allowed sources and mediums).
2. **Run the check.**
   ```
   python3 scripts/utm_check.py <links.csv | doc.md | folder> [--rules rules.json] [--casing lower|upper|any]
   ```
   - `--rules` takes the user's own list. `references/utm-rules.example.json` shows the format; its lists are a made-up example, not an official list. Use it only if the user says so, and say that it was the example.
   - Without a list, offer `--skip-allowed` only if the user says they have no plan; the output then says the check was skipped.
   - In documents, links with no UTM parameter are listed, not failed. `--all-links` fails them too (for a page where every link is a campaign link).
3. **If blocked on columns.** The script prints the columns it saw. Run again with `--column "<header>"` and say which column was used.
4. **Report.** End state first. Then each FAIL with file, line and parameter, each spelling split with its spellings, the NOT VERIFIED items, and the warnings (parameters after `#`, repeated non-UTM parameters, stray spaces).

## Rules

- Report the script's findings. Do not rewrite a link in the reply as if it were fixed.
- Never edit the user's file. Corrected links are the user's to make in their own tool.
- When a campaign is spelled two ways, name both and let the user pick the one to keep; do not choose for them.
- A value missing from the allowed list may be a new channel rather than a typo: say which, if the user's plan shows it.
- Untagged links in a document (privacy page, unsubscribe) are information, not failures.

## Not for

- Broken links, missing images or redirects on a site → use `link-check`.
- Trackers that fire before the consent banner is answered → use `consent-tracking-check`.
- Platform spend against invoices and budget → use `ad-spend-reconcile`.
- Placeholders such as `{{first_name}}` left in sales emails → use `outreach-check`.
- General rules on any CSV (not null, unique, ranges) → use `data-check`.

## Level

- beginner: explain what source, medium and campaign each mean in a report, and why `Email` and `email` become two rows.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
