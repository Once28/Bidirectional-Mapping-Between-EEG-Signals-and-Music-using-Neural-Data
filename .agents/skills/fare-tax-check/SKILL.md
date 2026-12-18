---
name: fare-tax-check
description: Checks booking prices in a CSV: fare plus each tax and fee against passenger and booking totals, the card charge at the stated rate, and refunds against what was paid. Use when someone asks "do these fares add up", "was the currency conversion right", "is this refund more than we took", or before booking totals go to finance or a client. Not for segment order, connection times, passenger names or duplicate bookings (use booking-data-check) or invoice numbering and tax rates (use invoice-check).
license: MIT
metadata:
  pack: travel
  version: 0.7.0
  needs: python3
---

# Fare tax check

Produces, for a set of bookings, every passenger total, booking total, tax or fee breakdown, currency conversion and refund that does not add up, with the expected figure beside the stated one.

## Done when

- `scripts/fare_tax_check.py` ran on the user's booking file, and its RESULT line is reported as it printed it.
- Each failure is named with its booking reference, the passenger where it applies, the stated and the expected amount.
- Bookings the script could not check (an unreadable amount, a conversion with no rate, a refund in a currency nothing was paid in) are listed as not verified, not counted as fine.
- The reply says which columns were read as taxes and as fees, and that the amounts were checked against each other only.

End in exactly one state: **pass** (every total, conversion and refund adds up), **fail** (a passenger or booking total off, a breakdown that does not match its total, a wrong conversion, a refund above what was paid, mixed currencies, rows that disagree), **not verified** (name the bookings and what could not be checked), or **blocked** (no file, no rows, or a booking or base fare column the script cannot find).

This is arithmetic on the amounts in the user's own file. It does not check any tax rule set: it does not say whether an airport tax, fuel surcharge or VAT is the right amount, is due, or may be refunded. The decimals per currency come from a small example list in `references/currency-decimals.json`, written from memory of ISO 4217 and marked unverified. It is not tax, legal or financial advice; a qualified person signs off on anything filed or charged.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The bookings | a CSV, one row per passenger per booking, with a booking reference and a base fare | ask for an export; end as blocked |
| The exchange rate | an `fx_rate` column where the charge is in another currency | without it the conversion is not verified; ask which rate applied |

A spreadsheet (.xlsx) or a PDF itinerary is not read directly: export the bookings to CSV first.

## Steps

The script is `scripts/fare_tax_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/fare_tax_check.py"`.

1. **Check needs.** Find the booking file. Read its header row only; do not add up rows by hand.
2. **Run the check.**
   ```
   python3 scripts/fare_tax_check.py <bookings.csv> [--decimals N] [--tolerance 0.01] [--fx-tolerance 0.01]
   ```
   - Columns starting `tax_` are taxes; `fee_`, `surcharge_` and `charge_` are fees. A `taxes` or `fees` column is checked against them. Add any other column with `--component "Airport charge"` (or `--component tax:YQ` for a tax).
   - `fx_rate` is units of the charged currency for one unit of the fare currency. When the charge fits the rate applied the other way, the script says so.
   - `paid` is read in the charged currency; refunds in `refund_currency`, else the charged currency.
   - The default tolerance is one minor unit of the currency; smaller differences are listed as rounding.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map booking="Ref No" --map passenger_total="Ticket amount"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with booking, passenger, stated and expected amount; the NOT VERIFIED items; warnings (unknown currency decimals, a rate with no charged amount, a passenger on two rows); then the rounding notes.

## Rules

- Report the script's numbers. Do not recompute totals by eye or correct a figure in the reply.
- Never edit the booking file. Corrections are the user's, in their own system.
- A conversion with no rate stays not verified. Do not look up or guess a market rate.
- A refund above what was paid is a finding even when the user expects goodwill top-ups: say so and let them record it as a separate payment.
- A column the script did not read as a tax or fee is not counted. If the totals fail because of one, rerun with `--component` and say so.

## Not for

- Segment order, connection times, passenger names and counts, travel dates, duplicate bookings → use `booking-data-check`.
- Invoice numbering, invoice tax at a stated rate, due dates → use `invoice-check`.
- Plain rules on any CSV (not null, unique) → use `data-check`.
- Whether a tax or fee is legally due, or which rate a card issuer should have used.

## Level

- beginner: explain base fare, taxes, carrier surcharges and fees, how a conversion rate reads, and why rounding per passenger can leave a cent on the booking.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
