---
name: rating-test
description: Compares the premiums a rating engine calculated with a table of expected results per test case and reports each difference, its percentage and whether it is within tolerance. Use when someone asks "do the premiums from the rating engine match our test cases", "regression test the new rates", or "which quotes came out wrong after the rate change". Not for gaps or overlaps in a rule table (use policy-rule-check) or comparing two whole exports (use data-diff).
license: MIT
metadata:
  pack: insurance
  version: 0.7.0
  needs: python3
---

# Rating test

Produces, for every test case, the expected and calculated premium, the difference and its percentage, and whether it is within the tolerance; plus missing, repeated and mis-rated cases.

## Done when

- `scripts/rating_test.py` ran on the user's expected table and the engine output, and its RESULT line is reported as it printed it.
- Each failing case is named with its case id, the expected and calculated premium and the difference.
- Cases whose premium is blank or not a number (DECLINE, ERROR) are listed as not verified, not counted as matching.
- Differences inside the tolerance are reported as info, with the tolerance used and where it came from.
- The reply says the check is against the user's own expected table, not a filed or approved rate plan.

End in exactly one state: **pass** (every case present once, inputs agree and premiums within tolerance), **fail** (a case missing or repeated in the output, an echoed input or currency that differs, or a premium outside tolerance), **not verified** (name the cases that could not be compared and why), or **blocked** (a file missing or empty, columns the script cannot find, repeated case ids in the expected table, or an `--out` file that already exists).

Insurance rates are regulated in most places. This skill checks the user's own test expectations, version as given in their file; it does not check a rate filing or any regulator's rules. It is not actuarial, legal or regulatory advice; a qualified actuary or pricing lead signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Expected table | CSV or JSON with a case id, the inputs and an expected premium per case | ask for it; end as blocked |
| Engine output | CSV or JSON from the rating engine with a case id and the calculated premium | ask the user to run the engine on the test cases and export the result; end as blocked |
| Tolerance | the figure the pricing team agreed, or the default in `references/defaults.json` | use the default and say it is an mstack default, not an agreed figure |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/rating_test.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/rating_test.py"`.

1. **Check needs.** Find both files. Read only their header rows; do not compare premiums by hand.
2. **Run the check.**
   ```
   python3 scripts/rating_test.py <expected.csv|.json> <engine-output.csv|.json> [--tolerance 0.01] [--tolerance-pct 0.5] [--out .mstack/rating-test.csv]
   ```
   - The default tolerance is in `references/defaults.json` (0.01, unverified mstack default). A `tolerance` column in the expected table sets it for one case.
   - `--tolerance-pct` allows the larger of the absolute and the percentage band.
   - If the output echoes input columns (age, region, sum_insured) with the same names, they are compared: a different input means the case was rated on other data.
   - `--out` writes a new per-case CSV and refuses to overwrite.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map id="Test No" --map actual="Gross Premium"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL with case id, expected, calculated and difference; the NOT VERIFIED cases; info lines within tolerance; and output cases that had no expected row (not tested).

## Rules

- Report the script's numbers. Do not recalculate a premium or decide by eye that a difference is fine.
- Never edit the expected table or the engine output. A wrong expectation is the user's to correct.
- Do not widen the tolerance to make a case pass. If the user asks for a wider one, run again with it and say both results.
- A DECLINE or error from the engine stays not verified, even when the expected table says the same; do not count it as a match.
- Do not judge whether a rate is fair, adequate or compliant. That is for a qualified person.

## Not for

- Gaps or overlaps in age, sum insured or region bands of a rule table → use `policy-rule-check`.
- Required fields and date order on claims → use `claim-completeness`.
- What changed between two whole exports by key → use `data-diff` (mstack-data), if installed.
- Writing the test cases themselves → use `test-cases` (mstack-test), if installed.

## Level

- beginner: explain absolute and percentage tolerance, and why an echoed input that differs makes the premium comparison meaningless.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
