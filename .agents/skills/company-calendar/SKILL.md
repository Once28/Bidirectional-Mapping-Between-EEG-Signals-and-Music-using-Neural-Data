---
name: company-calendar
description: Turns a CSV of filing, tax, licence and renewal deadlines into concrete dates and lists what is overdue, due in the next N days or has no owner. Use when someone asks "what company filings are due this quarter", "did we miss a deadline", "who owns the licence renewal", or wants a compliance calendar (.ics) from rules like "yearly 04-30". Not for contract notice periods (use contract-check) or invoice due dates (use invoice-check).
license: MIT
metadata:
  pack: legal
  version: 0.7.0
  needs: python3
---

# Company calendar

Produces, from the user's own deadline list, every due date in the coming months, the occurrences that are overdue, the ones due soon, and the rows nobody owns.

## Done when

- `scripts/company_calendar.py` ran on the user's CSV with an explicit `--as-of`, and its RESULT line is reported as it printed it.
- Each FAIL is named with its row, item and date: overdue, no owner, no date or rule, impossible date.
- Recurring rows the script could not judge (no `done_through`, a rule it cannot read) are listed as not verified, not counted as fine.
- The DUE SOON list is given with dates and owners; it is information, not a failure.
- If a calendar file was asked for, it is a new file and its path is given.

End in exactly one state: **pass** (nothing overdue, every row has an owner and a readable date), **fail** (an overdue occurrence, a missing owner, a missing or impossible date), **not verified** (name the rows and what could not be judged), or **blocked** (no file, no rows, columns the script cannot map, an output file that already exists).

Rule set: the user's CSV is the only rule set. The script reads rule grammar version 1 (see `--help`) and holds no country's statutory deadlines; it does not say whether a date is the legally right one, nor move dates for public holidays. This is not legal or tax advice; a qualified person (accountant, company secretary, lawyer) signs off the list itself.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The deadline list | a CSV with item, authority, due date or rule, owner | ask for an export; a spreadsheet goes to CSV first; end as blocked |
| What is done | a `status` column for one-off rows, `done_through` for recurring rows | without it past occurrences are not verified; ask the user |

## Steps

The script is `scripts/company_calendar.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/company_calendar.py"`.

1. **Check needs.** Find the CSV and read its header row only.
2. **Run the check.**
   ```
   python3 scripts/company_calendar.py <deadlines.csv> --as-of YYYY-MM-DD [--within 30] [--horizon 365] [--weekend next] [--out calendar.ics]
   ```
   - Rules: `once 2027-03-31`, `yearly 04-30`, `quarterly 1/15` (month of the quarter, day or `last`), `monthly 20`, `every 12 months from 2025-06-01`. A plain date in the due column is a one-off.
   - `done_through` on a recurring row is the due date of the latest occurrence already handled.
   - `--weekend next` moves Saturday and Sunday dates to Monday; use it only when the user says their authorities do so.
   - `--out` writes a new .csv or .ics and refuses to overwrite.
   - `references/example-deadlines.json` shows each rule form with made-up rows; `references/defaults.json` holds the default windows.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map item="Obligation" --map owner="Who"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with row, item and date, the NOT VERIFIED rows and what would settle them, the DUE SOON list with owners, warnings, and the calendar file path if one was written.

## Rules

- Report the script's dates. Do not work out a recurrence by hand or add deadlines the CSV does not hold.
- Never edit the user's CSV. Marking an item done is the user's change to make.
- A deadline the user believes exists but is not in the CSV is a question for them, not a row to invent. Do not name a statutory date from memory as fact.
- A missing owner fails even when the date is far away.
- A recurring row with no `done_through` stays not verified; do not assume the last occurrence was filed.

## Not for

- Notice periods, auto-renewal dates and term ends inside a contract → use `contract-check`.
- Invoice due dates and overdue unpaid invoices → use `invoice-check`.
- Whether terms of service match the refund and trial rules → use `terms-check`.
- Saving a one-off decision or reminder in the repository → use `remember`.

## Level

- beginner: explain the difference between a one-off date and a recurring rule, and what `done_through` means.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and DUE SOON lines and the RESULT line. Every check runs at every level.
