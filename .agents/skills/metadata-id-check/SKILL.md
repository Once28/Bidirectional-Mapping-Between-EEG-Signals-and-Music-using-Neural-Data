---
name: metadata-id-check
description: Checks ISBN-10, ISBN-13 and ISSN check digits, ISRC structure, duplicates and identifiers reused across titles in a catalog CSV or JSON. Use when someone asks "are these ISBNs valid", wants a title list or distributor metadata export checked before upload, or a label's ISRC sheet checked for clashes. Not for licence and rights dates (use rights-expiry-check), plain rules on any CSV (use data-check) or comparing two exports (use data-diff).
license: MIT
metadata:
  pack: publishing
  version: 0.7.0
  needs: python3
---

# Metadata id check

Produces, for a catalog file, every ISBN, ISRC and ISSN that is malformed or has a wrong check digit, every identifier used on two different titles or two formats, duplicate rows, and values a spreadsheet mangled.

## Done when

- `scripts/metadata_id_check.py` ran on the user's file, and its RESULT line is reported as it printed it.
- Each failure is named with its row, column, the value and the expected check digit or the rule it breaks.
- Each reuse names the identifier and every title and row it appears on.
- Values the script could not check (spreadsheet numbers like 9.78E+12, identifiers on rows with no title) are listed as not verified, not counted as fine.
- The reply says a right check digit does not prove the identifier was assigned or belongs to this publisher.

End in exactly one state: **pass** (every identifier is well formed and nothing is reused), **fail** (a wrong check digit or structure, a reuse across titles or formats, a duplicate, an isbn10 and isbn13 pair that disagree), **not verified** (name the rows and what could not be checked), or **blocked** (no file, unreadable, no identifier column the script can find).

The rules follow ISO 2108 (ISBN), ISO 3901 (ISRC) and ISO 3297 (ISSN) as written in `references/id-rules.json`; each entry there is marked unverified with the date it was written. Registration ranges, hyphen placement and agency records are not checked.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The catalog | a .csv, .tsv or .json list with an ISBN, ISRC or ISSN column | ask for an export; end as blocked |
| A title column | `title`, `track_title`, `journal_title` or `--map title=<header>` | without it reuse across titles is only checked where an identifier repeats |

A spreadsheet (.xlsx) or an ONIX XML file is not read directly: export the identifier, title and format columns to CSV first, with the identifier columns formatted as text.

## Steps

The script is `scripts/metadata_id_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/metadata_id_check.py"`.

1. **Check needs.** Find the catalog file. Read its header row only; do not check identifiers by eye.
2. **Run the check.**
   ```
   python3 scripts/metadata_id_check.py <catalog.csv | .tsv | .json> [--map isbn="Product ID"] [--allow-repeats]
   ```
   - Any column whose name contains isbn, isrc or issn is checked (print_isbn, ebook_isbn, isbn_10, e_issn).
   - A `format` column (hardback, ebook) lets it catch one ISBN on two formats; a `release` or `album` column lets one ISRC sit on several releases without being called a duplicate.
   - `--allow-repeats` is for catalogs with one row per territory or price, where the same identifier and title repeat on purpose. Ask before using it.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map isbn="EAN" --map title="Work title"`, and run again. Say which mapping was used.
4. **If values are not verified as spreadsheet numbers.** Ask the user to re-export with the identifier column as text. Do not rebuild the digits from 9.78E+12.
5. **Report.** End state first. Then each FAIL with row, value and the expected digit, each reuse with its titles and rows, the NOT VERIFIED items, and INFO lines (an ISSN on many issues, an ISRC on several releases) as normal, not as errors.

## Rules

- Report the script's findings. Do not work out a check digit by hand or suggest a corrected identifier as if it were the real one: a fixed check digit makes a different, possibly someone else's, number. The right identifier comes from the publisher's own records or agency.
- Never edit the catalog. Corrections are the user's to make.
- One ISBN on a hardback and an ebook is a finding even when the title is the same: each format needs its own.
- An ISRC on two releases of the same track is normal; an ISRC on two different track titles is not.
- A 9-digit ISBN or a 7-character ISSN usually lost its leading zero in a spreadsheet: say so, and still report it as a failure until the file is fixed.

## Not for

- Licence and rights windows, territories and exclusives → use `rights-expiry-check`.
- Rules on any CSV (not null, unique, pattern) → use `data-check`.
- What changed between two catalog exports → use `data-diff`.
- Buying, assigning or registering identifiers with an agency.
- Barcodes as images, or ONIX schema validation.

## Level

- beginner: explain what a check digit catches (a typed digit wrong, two digits swapped) and why one ISBN per format matters to retailers.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
