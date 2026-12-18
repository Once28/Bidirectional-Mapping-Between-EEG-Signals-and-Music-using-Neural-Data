---
name: rights-expiry-check
description: Checks a rights and licences CSV for grants that expire within N days, expired grants still marked in use, overlapping exclusive grants and assets used without a licence. Use when someone asks "which licences run out next quarter", "are we still selling titles whose rights ended", "do these exclusive deals clash", or before a catalogue goes to a new territory or platform. Not for ISBN, ISRC or ISSN check digits (use metadata-id-check) or plain rules on any CSV (use data-check).
license: MIT
metadata:
  pack: publishing
  version: 0.7.0
  needs: python3
---

# Rights expiry check

Produces, for a list of licences and rights, the grants that end soon, the expired grants still marked in use, the exclusive grants that clash, and every use of an asset that no grant covers.

## Done when

- `scripts/rights_expiry_check.py` ran on the user's rights CSV, with their usage list when one exists, and its RESULT line is reported as it printed it.
- Each FAIL is named with the asset, the row or licence id, and the dates, territory and media involved.
- Grants the script could not read (an unreadable or empty date, an exclusion such as "World excl. US", an exclusive flag that is not yes or no) are listed as not verified, not counted as fine.
- The date checked against (`--as-of`) and the expiring window (`--days`) are stated in the reply.

End in exactly one state: **pass** (no expired grant in use, no clashing exclusive grant, no unlicensed use; expiring grants are listed for information), **fail** (any of those, a grant that ends before it starts, or expiring grants when the user asked for them to fail), **not verified** (name the rows and what could not be checked, including "no usage list"), or **blocked** (no file, no rows, or no asset or end column the script can find).

No law or official rule set is applied: the script compares the terms written in the user's list with each other and with the date. It does not read contracts and does not know copyright law in any country. It is not legal advice; a rights manager or a lawyer signs off before titles are taken down or deals are changed.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Rights list | a CSV with one row per grant: asset, territory, media, start, end, exclusive (licensee, licence id and status help) | ask for an export from the rights system; end as blocked |
| Usage list | a CSV of where assets are used now: asset, territory, media, date | without it the unlicensed-use check is not verified; ask for a catalogue or store export |
| Territory groups | a JSON file when cells use group names (DACH, Nordics) | group names are read as plain codes; ask for the user's groups |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/rights_expiry_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/rights_expiry_check.py"`.

1. **Check needs.** Find the rights file and any usage file. Read the header rows only; do not judge rows by eye.
2. **Run the check.**
   ```
   python3 scripts/rights_expiry_check.py rights.csv --usage usage.csv [--days 90] [--as-of YYYY-MM-DD] [--groups groups.json]
   ```
   - `--days` is the expiring window; the default and the words read as "worldwide", "all media", "perpetual" and "in use" are in `references/rights-rules.json`.
   - `--groups` reads territory groups; `references/territory-groups.json` shows the format and its groups are examples only.
   - `--fail-on-expiring` when the user wants grants ending in the window to count as failures.
   - Give `--as-of` when the user names a date; otherwise say that today was used.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map end="Licence expiry" --map exclusive="Sole"` (and `--usage-map` for the usage file), and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with asset, rows and dates, the NOT VERIFIED items, the EXPIRING list with days left, and the WARN lines (a stale in-use flag a renewal already covers, an overlap with the same licensee).

## Rules

- Report the script's findings. Do not decide by eye that two grants do not clash or that a use is covered.
- Never edit the rights list or the usage list. Corrections belong in the user's rights system.
- A territory exclusion stays not verified until the user splits it into rows; do not guess what it leaves out.
- An overlap between two grants to the same licensee is a warning, not a clash; say it may be an overlapping renewal.
- Expiring grants are information unless the user asked for them to fail.

## Not for

- ISBN, ISRC or ISSN check digits and identifiers reused across titles → use `metadata-id-check`.
- Generic rules on any CSV (not null, unique, ranges) → use `data-check`.
- What changed between two rights exports → use `data-diff`.
- Reading or negotiating a licence agreement, or deciding who owns a right.

## Level

- beginner: explain what an exclusive grant is, why two exclusive grants for the same territory and media clash, and why an expired grant still marked in use matters.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and EXPIRING lines and the RESULT line. Every check runs at every level.
