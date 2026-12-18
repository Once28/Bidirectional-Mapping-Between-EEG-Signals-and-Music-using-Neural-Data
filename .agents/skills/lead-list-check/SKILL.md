---
name: lead-list-check
description: Checks a lead list CSV before outreach or a CRM import: duplicate emails, malformed addresses, a source and a lawful basis on every lead, and leads on a do-not-contact list or marked opted out, with row numbers and an optional cleaned copy. Use when asked "is this lead list ok to use", "dedupe these leads", "check the list before we email it" or before loading prospects into a CRM or sequence. Not for general data rules on any CSV (use data-check), checking the email text itself (use outreach-check) or a sending domain's DNS records (use mail-domain-check).
license: MIT
metadata:
  pack: sales
  version: 0.7.0
  needs: python3
---

# Lead list check

Produces, for one lead list, the rows that fail (bad email, repeat email, no source, no or unknown lawful basis, do not contact), the rows to review (role and free-mail addresses, one person twice, legitimate interest where consent is expected), and on request a cleaned copy.

This checks the list against the rules the user gives it. It is not legal advice on email or privacy law; the user, or someone who knows the rules where their leads live, decides what is allowed.

## Done when

- `scripts/lead_check.py` ran on the list, and the reply quotes its counts and RESULT line.
- Every failing lead is named by line number and email, grouped by reason.
- The do-not-contact check ran against the user's list or opt-out column, or the user said there is none (`--no-suppress`).
- If a cleaned copy was asked for, it is a new file, and the reply names it and how many leads it kept.

End in exactly one state: **pass** (every check ran, no lead failed; warnings may remain), **fail** (at least one lead failed a check), **not verified** (a check could not run: no do-not-contact source, rows with the wrong number of cells, consent countries asked for but no country column), or **blocked** (no file, no email column, no leads, a missing `--suppress` file, a `--clean` file that already exists).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The lead list as CSV | the path exists | ask for it; for `.xlsx`, ask the user to export the sheet to CSV; end as blocked |
| A do-not-contact source | a `--suppress` file, an opt-out column, or the user says there is none | ask; without it the result is not verified |

## Steps

The script is `scripts/lead_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/lead_check.py"`.

1. **Check needs.** Ask whether there is a do-not-contact or unsubscribe list. Do not assume there is none.
2. **Run it.**
   ```
   python3 scripts/lead_check.py leads.csv --suppress dnc.csv [--countries-need-consent default] [--allowed consent,contract] [--clean NEW_FILE]
   ```
   - Columns are found by name. If the email, source or basis column has another header, map it: `--map consent="Lawful basis"`. Say which mapping was used.
   - `--no-suppress` only when the user says they keep no do-not-contact list.
   - `--countries-need-consent default` lists leads with legitimate interest in countries where marketing email usually needs consent (`references/consent-countries.json`, unverified). It warns; it never fails.
3. **Clean only if asked.** `--clean NEW_FILE` writes a copy without failing rows and repeat emails. It never touches the input and refuses an existing file.
4. **Report.** End state first. Then the counts, each FAIL group with line numbers, the warnings, and where the cleaned copy is.

## Rules

- Quote the script's counts and line numbers. Do not dedupe or count by eye.
- Never fill in a missing source or lawful basis yourself, and never change "cold" or a blank into "legitimate-interest". The user records the real basis.
- A lead on the do-not-contact list fails even if it is a customer. Say so; the user decides.
- The email check is syntax only. It does not prove an address exists, and nothing is sent or looked up.
- Role and free-mail addresses are warnings, not failures.
- The input file is never edited.

## Not for

- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- Fixing messy values in a dataset → use `data-clean`.
- A first look at an unknown file → use `data-profile`.
- The email or sequence text (placeholders, unsubscribe line) → use `outreach-check`.
- SPF, DKIM and DMARC of the sending domain → use `mail-domain-check`.

## Level

- beginner: explain what a lawful basis and a do-not-contact list are, and why a repeat email annoys a lead.
- standard: as written.
- expert: the FAIL groups and the RESULT line. Every check runs at every level.
