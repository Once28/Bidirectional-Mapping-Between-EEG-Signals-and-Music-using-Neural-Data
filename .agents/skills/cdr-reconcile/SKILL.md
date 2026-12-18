---
name: cdr-reconcile
description: Reconciles call detail records (CDRs) with billed usage per account and period and lists unbilled, double-billed and mis-rated records. Use when someone asks "are all our calls billed", "check the CDRs against the bill" or suspects revenue leakage after a billing run; counts, minutes with rounding rules, data volume and amounts are compared. Not for phone number formats (use number-format-check), a row-by-row diff of two exports (use data-diff) or cloud usage bills (use cost-watch).
license: MIT
metadata:
  pack: telecom
  version: 0.7.0
  needs: python3
---

# CDR reconcile

Produces, for a CDR export and a billing export, every chargeable record that was not billed, billed twice, billed to the wrong account or period, or billed at a quantity or amount other than the rating rules give, with totals per account and period.

## Done when

- `scripts/cdr_reconcile.py` ran on the user's CDR file and billing file, and its RESULT line is reported as it printed it.
- Each FAIL is named with its record id (or account, period and type for a summary bill) and the rated against billed value.
- Records the script could not rate or match (no rule for the type, duplicate CDR ids, unreadable times) are listed as not verified, not counted as fine.
- The reply says which rating rules were used (the user's file, the CDR's own rated amount column, or the example rules) and that the example prices are made up.

End in exactly one state: **pass** (every chargeable CDR billed once, to the right account and period, at the rated quantity and amount), **fail** (any unbilled, double-billed, no-CDR, wrong-account, wrong-period or mis-rated finding), **not verified** (name the records and why, or say the bill is a summary with no record ids), or **blocked** (a file missing, columns the script cannot map, or the findings file already exists).

The check compares the user's own records with the user's own rate rules. It does not say whether a tariff is the agreed or lawful one, and it is not a regulatory billing-accuracy audit; a qualified person in the billing team signs off. CDRs hold subscriber data: the files stay on this machine and nothing is uploaded.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| CDR export | a CSV, one row per call, message or data session, with record id, account, start time, type, duration or bytes | ask for the mediation or switch export; end as blocked |
| Billing export | a CSV of billed lines with the record id, or one row per account and period | ask for it; end as blocked |
| Rating rules | a JSON rules file, or a rated amount column on each CDR | without either, mis-rating is not verified; ask for the rate plan |

## Steps

The script is `scripts/cdr_reconcile.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/cdr_reconcile.py"`.

1. **Check needs.** Find both files. Read only their header rows; do not read every record by hand.
2. **Pick the rules.** Use the user's rules file if there is one. `references/rating-rules.json` shows the format (first block, increment such as `60/60` or `30/6`, unit size, price per unit, whether zero-length calls are charged); its prices are made up. Use it only to show the format, or when the user says to, and say so in the report.
3. **Run the check.**
   ```
   python3 scripts/cdr_reconcile.py cdrs.csv billed.csv --rules rules.json [--period YYYY-MM] [--cycle-day 15] [--out findings.csv]
   ```
   - By default only the periods in the billing file are reconciled; CDRs from later periods are listed as information, not as unbilled.
   - `--cycle-day` sets a bill cycle that does not start on the 1st.
   - A summary bill (no record id) compares counts, quantities and amounts per account, period and type. Add `--totals-only` only when the user says totals are all they need; otherwise it ends as not verified.
   - `--out` writes the findings to a new CSV and refuses to overwrite one.
4. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map record_id="Call Ref" --map start="Began"`, and run again. Say which mapping was used.
5. **Report.** End state first. Then the FAIL lines grouped by kind (unbilled, double-billed, no CDR, wrong account, wrong period, mis-rated), the NOT VERIFIED lines, the per account and period table, and warnings such as time zone offsets near a period end.

## Rules

- Report the script's numbers. Do not re-rate a call by eye or round a duration in the reply.
- Never edit the CDR or billing files. Corrections and credits are the billing team's to make.
- A zero-length call with no billed line is not unbilled when the rules do not charge zero usage; do not list it.
- A type with no rule stays not verified. Do not guess a price per minute or per MB.
- One cent within the tolerance is rounding and is listed as information; a larger difference is mis-rated.

## Not for

- Checking that phone numbers are valid E.164 → use `number-format-check`.
- What changed between two exports, row by row → use `data-diff`.
- Cloud or API usage bills against a budget → use `cost-watch`.
- Checking the maths and numbering of the invoices themselves → use `invoice-check`.

## Level

- beginner: explain what a CDR is, what 60/60 and 30/6 rounding mean, and why a call billed in the wrong cycle matters.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
