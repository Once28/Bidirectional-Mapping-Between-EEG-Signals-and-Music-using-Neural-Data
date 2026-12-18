---
name: fx-check
description: Checks currency conversions against the user's rates file: the rate for each date, converted amounts recomputed with the declared rounding, and missing or stale rates listed. Use when someone asks "did we convert these at the right rate", "check the EUR to USD amounts in this export", or before converted figures go into the books or a report. Not for matching a bank statement to the books (use reconcile) or tying report totals to the ledger (use report-tie-out).
license: MIT
metadata:
  pack: finance
  version: 0.7.0
  needs: python3, a CSV of conversions, the user's rates file (CSV or JSON)
---

# FX check

Produces, for a CSV of currency conversions, every stated rate that differs from the rates file for that date, every converted amount that does not recompute, and every conversion whose rate is missing or stale.

## Done when

- `scripts/fx_check.py` ran on the user's conversions with the user's rates file, and its RESULT line is reported as printed.
- Each FAIL names the conversion id, the rate or amount on the row, and the expected value.
- Each MISSING or STALE rate is listed by conversion id as not verified, never counted as fine.
- The reply states the rounding mode, the decimals and the carry-forward limit that were used.

End in exactly one state: **pass** (every rate and amount matches), **fail** (a stated rate or converted amount differs, or the rates file has two rates for one pair and date), **not verified** (name the conversions with a missing or stale rate or an unreadable value), or **blocked** (no rates file, no rows, or columns the script cannot map).

This is arithmetic against the user's own rates file, with currency decimals from an example ISO 4217 minor-units list (`references/currency-decimals.json`, unverified, edition not checked). It does not check which rate IAS 21, ASC 830 or a tax rule requires (spot, average or closing). It is not accounting or tax advice; a qualified person signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Conversions | a CSV with date, from and to currency, amount, converted amount (rate optional) | ask for an export; end as blocked |
| Rates file | CSV or JSON with date, from, to, rate, from the user's source | without it nothing can be checked; ask for it, end as blocked |
| Declared rounding | the user's policy (half-up, half-even, down) | use half-up and say it was assumed |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/fx_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/fx_check.py"`.

1. **Check needs.** Find the conversions file and the rates file. Read their header rows only.
2. **Ask for what is not stated.** The rounding mode and whether a Friday rate may cover a weekend (a carry-forward limit in days). If the user does not know, run with the defaults in `references/defaults.json` and say so.
3. **Run the check.**
   ```
   python3 scripts/fx_check.py conversions.csv --rates rates.csv [--max-age 3] [--rounding half-even] [--decimals 2] [--allow-inverse]
   ```
   - One rate row means 1 `from` = rate `to`. `--allow-inverse` lets a USD/EUR rate serve EUR/USD as 1/rate; use it only when the user's rates file is quoted that way.
   - `--tolerance` allows a difference on converted amounts; the default is 0.
4. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map amount="Amt (src)" --map converted="Amt (USD)"`, run again, and say which mapping was used.
5. **Report.** End state first. Then each FAIL with the conversion id and the expected value, the MISSING and STALE rates, the WARN lines (rates carried forward, inverses), and the rounding, decimals and limit used.

## Rules

- Report the script's numbers. Do not recompute a conversion by eye or fetch a rate from the web to fill a gap.
- A missing or stale rate stays not verified. Do not pick a nearby date or a remembered rate.
- Never edit the conversions or the rates file. Corrections are the user's to make in their own system.
- A one-cent difference is a FAIL at tolerance 0. If the user's policy allows it, they set `--tolerance` and the reply says so.
- Two different rates for one pair and date in the rates file is a finding about the rates file, not the conversions.

## Not for

- Matching a bank statement to the books line by line → use `reconcile`.
- Debits equal credits, trial balance ties to the ledger → use `ledger-balance`.
- Report totals and subtotals tied back to the ledger → use `report-tie-out`.
- Rules on any CSV (not null, unique, ranges) → use `data-check` if installed.
- Fetching today's market rates, or deciding which rate an accounting standard requires.

## Level

- beginner: explain what a carried-forward rate is, why half-up and half-even can differ by a cent, and why JPY has no decimals.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and RESULT lines and the settings used. Every check runs at every level.
