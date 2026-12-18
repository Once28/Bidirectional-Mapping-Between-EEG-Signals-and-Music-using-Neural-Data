---
name: booking-data-check
description: Checks a booking export (CSV or JSON) for segments out of time order, short connections, travel before the booking date, passengers missing across segments and double bookings. Use when someone asks "check these bookings", "is this itinerary consistent", "did we book anyone twice on the same flight", "do the passenger names match on every leg", or before a booking file goes to a client or agency. Not for fare, tax and refund maths (use fare-tax-check) or plain data rules on any CSV (use data-check).
license: MIT
metadata:
  pack: travel
  version: 0.7.0
  needs: python3
---

# Booking data check

Produces, for a set of bookings, every segment out of time order, every connection shorter than the minimum, every trip dated before its booking, every passenger missing, doubled or spelled differently across segments, and every passenger booked twice on the same flight.

## Done when

- `scripts/booking_data_check.py` ran on every booking file the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its booking reference, segment and the values involved (times, gap, names).
- Bookings the script could not check (no arrival time, an unreadable time, no booking date, times that mix UTC offsets and local times) are listed as not verified, not counted as fine.
- The reply says which minimum connection time was used and whether it came from the user's own rules file or the example file.

End in exactly one state: **pass** (order, connections, passengers and dates check out), **fail** (a segment departs before the previous one arrives, a connection below the minimum, travel before booking, a passenger missing or listed twice, a count that does not match, a duplicate booking, origin equal to destination), **not verified** (name the bookings and what could not be checked), or **blocked** (no bookings found, or columns the script cannot map).

The thresholds in `references/connection-rules.json` are mstack example values, not any airport's published minimum connection times; the script says so in its output.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The bookings | a CSV with one row per passenger per segment, a .json file, or a folder of .json bookings | ask for an export; end as blocked |
| Minimum connection times | the user's own rules file, or `--min-connection` | without them the example default (45 min) is used and the reply says so |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first, or run `sheet-audit` first if it is installed.

## Steps

The script is `scripts/booking_data_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/booking_data_check.py"`.

1. **Check needs.** Find the booking file or folder. Read its header row; do not read every booking by hand.
2. **Run the check.**
   ```
   python3 scripts/booking_data_check.py <bookings.csv | bookings.json | folder> [--rules rules.json] [--min-connection 60]
   ```
   - Rows with the same booking reference form one booking; rows with the same segment number form one segment.
   - `--rules` takes the user's thresholds in the format of `references/connection-rules.json`, including a minimum per airport (`"by_airport": {"value": {"DEL": 75}}`).
   - Times with a UTC offset (`2026-12-01T08:00+05:30`) also let the script check that each segment lands after it takes off. Local times without an offset are compared only at the same airport.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map booking_ref="PNR" --map passenger="Pax Full Name"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with booking reference and segment, the NOT VERIFIED items, the warnings (names spelled differently, rows that disagree) and the stopovers it listed.

## Rules

- Report the script's findings. Do not work out connection times by eye or correct a time in the reply.
- Never edit the booking file. Changes belong in the booking system, made by the user.
- A name spelled two ways on two segments is a failure when the script cannot match them; a ticket in a name that does not match the passport can be refused at the gate. Say so; do not decide they are the same person.
- A short connection against the example minimum is still reported as a failure; tell the user to rerun with their airport's real minimum if they have it.
- Cancelled rows (status cancelled, void, XX) are left out by the script and listed; mention them, do not count them as duplicates.

## Not for

- Base fare, taxes, fees, currency conversion or refunds adding up → use `fare-tax-check`.
- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- What changed between two booking exports → use `data-diff`.
- Visa, passport or fare-rule questions, or whether a flight really exists.
- Making, changing or cancelling a booking.

## Level

- beginner: explain what a minimum connection time is and why local times without an offset cannot be compared between airports.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
