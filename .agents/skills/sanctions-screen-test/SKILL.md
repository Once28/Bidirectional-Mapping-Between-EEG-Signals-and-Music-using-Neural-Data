---
name: sanctions-screen-test
description: Tests sanctions screening: the list file is current, has its columns and rows, and known exact, transliterated and fuzzy test names got the expected hits and misses. Use when someone asks "is our sanctions list up to date", "did screening catch our test names", "why did this test name not alert", or wants a watchlist screening tool tested before an audit. Not for matching a bank statement to the books (use reconcile) or plain rules on any CSV (use data-check).
license: MIT
metadata:
  pack: finance
  version: 0.7.0
  needs: python3
---

# Sanctions screen test

Produces, for one screening run, whether the list was current and complete, and which test names were missed, falsely hit or matched to the wrong list entry.

## Done when

- `scripts/sanctions_screen_test.py` ran on the list file, the test name set and the screening export, and its RESULT line is reported as printed.
- The list date, its age on the as-of date and the age limit used are stated, with where the date came from.
- Every missed hit, false positive and wrong-entry match is named by test id, variant and name.
- Tests with no result row, an unreadable hit value, or an expected entry missing from the list are listed as not verified.
- The reply names the rule set used (the defaults file's `rule_set`, or the user's own policy values) and says the defaults are unverified examples.

End in exactly one state: **pass** (list current with its columns and rows, every test as expected), **fail** (stale, future-dated, empty or wrong-columned list, a missed hit, a false positive, a wrong entry), **not verified** (no list date, a variant kind missing from the test set, a test that was not run), or **blocked** (a file missing, columns the script cannot find).

This checks the user's export against the user's own expectations and policy settings (`references/screening-defaults.json`, rule set "mstack example screening-test policy 2026-12-10"). It is not the rule of OFAC, the UN, the EU, UK OFSI or any other authority, it does not screen anyone, and it does not judge a match threshold. It is not legal or compliance advice; a qualified compliance officer signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The list file | the CSV the screening system loaded, with its date in the file or known to the user | ask for the export; end as blocked |
| A test name set | CSV: test_id, name, variant (exact, transliterated, fuzzy, control), expected (hit, miss), expected_entry | ask the user to write one; do not invent expected results for them |
| The screening export | the tool's results for the test names: test_id or name, a hit column, the matched entry | ask them to run the test names through their tool; end as blocked |

## Steps

The script is `scripts/sanctions_screen_test.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/sanctions_screen_test.py"`.

1. **Check needs.** Find the three files. Read only their header rows.
2. **Run the test.**
   ```
   python3 scripts/sanctions_screen_test.py --list list.csv --tests test-names.csv --results export.csv [--as-of YYYY-MM-DD] [--max-age 7] [--list-date YYYY-MM-DD] [--columns entry_id,name,program]
   ```
   - `--as-of` is the date the screening ran; without it the script uses today.
   - `--max-age` and `--columns` come from the user's policy. The defaults are examples, and the script prints a note saying so.
   - If the export says "Escalated" or "Review" for a hit, ask which it means, then pass `--hit-word` or `--miss-word`.
3. **If blocked on columns.** The script prints the columns it saw. Ask the user which column is which, or have them rename the header in a copy. Never edit their file.
4. **Report.** End state first. Then the list date and age, each FAIL with test id and variant, the NOT VERIFIED items, the per-variant tally and the warnings.

## Rules

- A missed hit is the serious finding: say which variant kind it was (a fuzzy miss points at the match threshold, a transliterated miss at name normalisation). Do not tune the user's threshold.
- A false positive is a finding, not a pass: it costs reviewers time and may hide real alerts.
- No list date means the list's currency is not verified. Do not take the file's modified time as its publish date.
- Do not add names to the test set or decide expected results for the user; a test set is the user's own control.
- Never claim a name is or is not sanctioned. The test only says whether the tool behaved as the user expected.

## Not for

- Matching a bank statement to the books line by line → use `reconcile`.
- Debits equal credits, trial balance to ledger → use `ledger-balance`.
- Rules on any CSV (not null, unique, ranges) → use `data-check`.
- Screening a real customer or deciding whether to block a payment.

## Level

- beginner: explain exact, transliterated and fuzzy variants, and why a control name that should miss matters.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
