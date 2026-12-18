---
name: tariff-test
description: Tests a billing engine's tariff maths against a table of expected bills, recomputing fixed, energy, time-of-use, demand and tax charges per test case and showing each difference. Use when someone asks "do our bills match the expected test bills", "check the TOU and demand charges our billing system produced", or after a rate engine or tariff change. Not for gaps, duplicates or spikes in interval meter data (use meter-data-check), checking sent invoices (use invoice-check) or cloud spend (use cost-watch).
license: MIT
metadata:
  pack: energy
  version: 0.7.0
  needs: python3
---

# Tariff test

Produces, for each test case, a table of every bill component as billed, as expected and as recomputed from the tariff and the usage profile, with each difference named.

## Done when

- `scripts/tariff_test.py` ran on the user's cases, tariffs and billing output, and its RESULT line is reported as it printed it.
- Each FAIL is named with its case, component, billed amount, expected amount and difference.
- A case whose expected table disagrees with the recomputation is reported as a possible wrong test case, not as a billing bug, when the billing output agrees with the recomputation.
- Cases or components the script could not recompute or compare (a tariff not in the file, a tariff rule it does not model, TOU without interval data, a missing bill) are listed as not verified, not counted as fine.
- The reply says the maths was checked against the tariff file given, not against the approved tariff.

End in exactly one state: **pass** (every component matches the table and the recomputation), **fail** (a component differs beyond the tolerance, the expected table contradicts the tariff, a billed total is not the sum of its parts, or a case is billed twice), **not verified** (name the cases and components and why), or **blocked** (a file is missing or unreadable, or the cases or bills have no case or tariff column).

This is arithmetic on the user's own tariff file, usage profiles and bills. Tariffs are set by utilities and regulators; the script does not know whether the file matches the published, current tariff. It is not billing, legal or regulatory advice; a qualified person in the billing or rates team signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Test cases | a CSV: case, tariff, usage file or kwh, optional days, expected fixed, energy, tou, demand, tax, total | ask for the expected-bill table; end as blocked |
| Tariffs | a JSON file of the tariffs the cases name | ask for it; `references/example-tariffs.json` shows the format |
| Billing output | a CSV of the engine's bills, wide (case + components) or long (case, component, amount) | ask for an export; end as blocked |
| Usage profiles | interval CSVs (timestamp, kwh) for TOU and demand cases | those components end as not verified |

## Steps

The script is `scripts/tariff_test.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/tariff_test.py"`.

1. **Check needs.** Find the cases table, tariff file and billing output. Read their header rows; do not open every usage file by hand.
2. **Write the tariff file if needed.** If the user's tariff is only in a document, copy its rates into JSON in the format of `references/example-tariffs.json` and show the user the file before running. Its example rates are made up. Never invent a rate the document does not state.
3. **Run the test.**
   ```
   python3 scripts/tariff_test.py --cases cases.csv --tariffs tariffs.json --bills billing_output.csv [--interval-minutes 15] [--decimals 2] [--tolerance 0.01] [--out diffs.csv]
   ```
   - Usage paths in the cases file are relative to that file.
   - Rounding order and tolerance defaults are in `references/defaults.json`; `--tolerance 0` demands exact matches.
   - `--out` writes the comparison table to a new CSV; it refuses to overwrite.
4. **If blocked on columns.** The script prints the columns it saw. Ask the user which column is the case id or tariff, or ask for a renamed export. Say what was used.
5. **Report.** End state first. Then each FAIL with case, component and difference, grouped by case; then NOT VERIFIED items, WARN lines (irregular intervals, bills for unknown cases) and rounding notes.

## Rules

- Report the script's numbers. Do not recompute a bill by eye or correct a figure in the reply.
- Never edit the cases, tariffs, usage or billing files. Fixes belong in the billing engine or the test table.
- When the expected table and the billing output disagree but the billing output matches the recomputation, say the test case looks wrong; the user decides which is right.
- A tariff rule the script does not model (ratchets, minimum bills, proration of block limits) stays not verified. Do not approximate it.
- Tax and tariff rates come from the user's file. Do not look one up or guess a utility's rate.
- Irregular intervals are a warning; point to `meter-data-check` if installed, or list the gaps the script reported.

## Not for

- Gaps, duplicates, spikes or falling registers in interval meter data → use `meter-data-check`.
- Checking issued invoices for numbering, maths and due dates → use `invoice-check`.
- Cloud or SaaS spend against a budget → use `cost-watch`.
- Designing a tariff or forecasting a customer's bill.

## Level

- beginner: explain fixed, energy, time-of-use and demand charges, and why demand uses kW from interval kWh.
- standard: as written.
- expert: the per-case tables, FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
