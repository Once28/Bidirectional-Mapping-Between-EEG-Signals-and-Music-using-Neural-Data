---
name: number-format-check
description: Checks phone numbers in a CSV are valid E.164 (plus, country code, length), shows local forms like 020 7946 0018 as +44 for a stated default country, and lists duplicates once normalised. Use when asked "are these phone numbers in E.164", "normalise the mobile column to +44", "which numbers are malformed" or before loading contacts into an SMS or calling system. Not for general data rules on any CSV (use data-check) or cleaning other values (use data-clean).
license: MIT
metadata:
  pack: telecom
  version: 0.7.0
  needs: python3
---

# Number format check

Produces, for every phone number in a dataset, whether it is E.164 as written, what it becomes once normalised, why it fails, and which numbers are the same once normalised.

## Done when

- `scripts/number_format_check.py` ran on every phone column the user named, and its RESULT line is reported as printed.
- Each failure is named with its row (and id, if there is an id column) and the reason the script gave.
- Local numbers are either normalised with a default country the user confirmed, or listed as not verified.
- Duplicates after normalising are listed with every row they appear on.
- The reply says the country codes and lengths came from a small example reference marked unverified, and that format is not proof a number is assigned or reachable.

End in exactly one state: **pass** (every number is E.164 or normalises to it), **fail** (bad characters, an extension, a wrong length, more than 15 digits, a local number that does not fit, an empty cell, a duplicate), **not verified** (local numbers with no default country, a country code the reference does not list), or **blocked** (no file, no phone column, an unknown default country, an output file that already exists).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The numbers | a .csv with a phone column, or a .txt with one number per line | ask for an export; end as blocked |
| Default country | the user names it, or every number starts with + | local formats stay not verified; ask which country |
| Country rules | `references/country-codes.json` (13 example countries) or the user's own file | a missing country is not verified; offer to add it to their own file |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/number_format_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/number_format_check.py"`.

1. **Check needs.** Find the file. Read its header row only. If the data mixes countries and some numbers have no +, ask which default country to use; do not guess one from names or area codes.
2. **Run the check.**
   ```
   python3 scripts/number_format_check.py <data.csv | numbers.txt> [--column phone] [--id account] [--default-country GB]
   ```
   - `--strict` fails numbers that only need spaces removed or a local form rewritten, for data that has to be stored as E.164 already.
   - `--allow-duplicates` lists duplicates as warnings when shared lines are expected (a household, a switchboard).
   - `--allow-empty` when the phone field is optional.
   - `--countries own.json` uses the user's own reference in the same format.
3. **If blocked on columns.** The script prints the columns it saw. Run again with `--column <name>` (repeatable) and say which column was used.
4. **If the user wants the normalised values,** add `--out <new file>.csv`. The script writes a new file with `<column>_e164` and `<column>_status` and refuses to overwrite anything.
5. **Report.** End state first. Then each FAIL with row and reason, the NOT VERIFIED rows and what would settle them, the duplicates, and how many numbers only need normalising.

## Rules

- Report the script's results. Do not rewrite a number by hand in the reply or fix the file in place.
- A local number with no default country stays not verified. Do not infer the country from a name, a city or an area code.
- A country code missing from the reference is not a failure. Say it is outside the example set and offer to add the country, with its source, to the user's own file.
- The reference values were written from memory and are marked unverified; say so when a length decides a failure.
- Valid format says nothing about whether the number is in service, belongs to the contact or may be called or texted.

## Not for

- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- Cleaning names, dates or codes in a CSV → use `data-clean`.
- Call records against billed usage → use `cdr-reconcile`.
- Duplicate emails, opt-outs and consent on a lead list → use `lead-list-check`.

## Level

- beginner: explain E.164 (a plus, a country code, then the national number with its leading 0 dropped in most countries) and why a local number needs a country.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and duplicate lines and the RESULT line. Every check runs at every level.
