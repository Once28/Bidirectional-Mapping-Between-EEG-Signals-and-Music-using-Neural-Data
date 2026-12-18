---
name: ledger-balance
description: Checks a general ledger or journal export: every journal entry's debits equal its credits, the trial balance ties to the ledger account totals, and lines posted to unknown or inactive accounts or into closed periods are listed. Use when someone asks "do my journal entries balance", "the trial balance is out", "check the GL before close" or "did anyone post into a locked month". Not for matching a bank statement to the books (use reconcile) or tying a report's totals to the trial balance (use report-tie-out).
license: MIT
metadata:
  pack: finance
  version: 0.7.0
  needs: python3
---

# Ledger balance

Produces, for a journal export, the entries whose debits and credits differ, the accounts where the trial balance and the ledger disagree, and the lines posted to an account not in the chart or into a closed period.

## Done when

- `scripts/ledger_balance.py` ran on the user's journal, and its RESULT line is reported as it printed it.
- Each unbalanced entry is named with its debits, credits and the difference.
- Each trial balance account that does not tie is named with both figures and the difference.
- Each line on an unknown or inactive account, and each entry dated in a closed period, is named with its entry id.
- Checks with no input (no chart of accounts, no trial balance, no lock date) are reported as not verified or as skipped at the user's request, never as passed.

End in exactly one state: **pass** (every entry balances, the trial balance ties, no bad accounts or closed-period postings), **fail** (any of those found), **not verified** (name the check or entry that could not be checked and why), or **blocked** (no journal, or columns the script cannot map).

Rule set: double-entry arithmetic only (debits equal credits), against the user's own chart of accounts and lock dates. It does not check against GAAP, IFRS or any other accounting standard, and does not judge whether an entry is the right one. It is not accounting or audit advice; a qualified accountant signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The journal | a CSV with one row per journal line: entry id, account, debit and credit (or one signed amount), date | ask for a GL or journal export; end as blocked |
| Chart of accounts | a CSV with an account column, optionally name and active | without it unknown accounts are not verified; ask for it |
| Trial balance | a CSV with account plus debit/credit or a signed balance | without it the tie is not verified; ask for it |
| Lock date | the date the books are closed through, or the closed months | without it closed periods are not verified; ask for it |

A spreadsheet (.xlsx) is not read directly: export each sheet to CSV first.

## Steps

The script is `scripts/ledger_balance.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/ledger_balance.py"`.

1. **Check needs.** Find the journal, chart of accounts and trial balance files. Read their header rows only. Ask for the lock date if the user did not give one.
2. **Run the check.**
   ```
   python3 scripts/ledger_balance.py journal.csv --accounts accounts.csv --trial-balance tb.csv --closed-through 2026-09-30 [--closed-period 2026-10] [--as-of 2026-11-30]
   ```
   - `--as-of` compares the trial balance with journal lines up to that date; use the trial balance's own date.
   - The ledger has to hold the opening balances as entries when the trial balance is a closing one; say so if the ties are off by an opening amount.
   - Only when the user asks for part of the job, name the rest with `--skip accounts,periods,tb`; skipped checks are listed as skipped.
   - `--tolerance` defaults to 0.00 from `references/defaults.json`; change it only when the user names a rounding allowance.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map entry="JE #" --map account="GL code"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with its entry id or account and the figures, each NOT VERIFIED item, anything skipped, and the warnings (single-line entries, a line with both a debit and a credit, mixed dates inside one entry).

## Rules

- Report the script's figures. Do not re-add the columns by eye or correct a figure in the reply.
- Never edit the journal or the trial balance. Corrections are journal entries the user posts in their own system.
- An opening entry dated inside a closed period is still listed; the user decides whether it is allowed.
- A trial balance that ties but whose own debits and credits differ is still a fail.
- Do not suggest which side of an unbalanced entry is wrong unless the user's source documents show it.

## Not for

- Matching a bank statement to the books line by line → use `reconcile`.
- Tying a financial report's totals and subtotals back to the trial balance → use `report-tie-out`.
- Checking currency conversions at the stated rate → use `fx-check`.
- Invoice numbering, line and tax maths → use `invoice-check`.
- Plain column rules on any CSV → use `data-check`.

## Level

- beginner: explain what a journal entry, a trial balance and a lock date are, and why debits equal credits.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and RESULT lines only. Every check runs at every level.
