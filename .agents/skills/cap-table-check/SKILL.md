---
name: cap-table-check
description: Checks a cap table CSV by arithmetic: shares per class against stated and authorised totals, options against the pool, vesting on a date, fully diluted ownership, and a round's price, new shares and dilution per holder. Use when asked "does our cap table add up", "is the vesting right", "how much do we get diluted in this round", or before a cap table goes to investors or counsel. Not for CAC or LTV maths (use unit-economics), months of cash (use runway) or a workbook's formulas (use sheet-audit).
license: MIT
metadata:
  pack: money
  version: 0.7.0
  needs: python3
---

# Cap table check

Produces totals per share class, the option pool used and left, vesting per grant on a given date, fully diluted ownership per holder, and for each modelled round the price, new shares, post-money and every holder's ownership before and after.

This is arithmetic on the user's own table. It is not legal or tax advice, and it does not judge whether terms are fair. Counsel signs off a cap table before it is shared with investors or used in a filing.

## Done when

- `scripts/cap_table.py` ran on the holdings CSV, with `--summary` when the user has stated totals or percentages, and `--rounds` when a round is being modelled.
- Vesting ran with an explicit `--as-of` date, and the reply names it.
- Every mismatch is named with the holder or round and the computed value; every SAFE or note left unconverted is listed.
- The reply's figures are copied from the script's output.

End in exactly one state: **pass** (every total, the pool, vesting, percentages and round maths match), **fail** (a class total, issued above authorised, options above the pool, exercised above granted, a vesting figure, a percentage, a price, new shares or post-money is wrong), **not verified** (a SAFE or note without conversion terms, vesting with no start date, unreadable rows; the rest is still checked), or **blocked** (no holder or shares column, an unreadable file, bad summary JSON).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The cap table as CSV | one row per holding or grant, with holder and shares | ask for it; a workbook (.xlsx) is exported to CSV first, or run `sheet-audit` on it if installed; end as blocked |
| Stated figures (optional) | a summary JSON: authorised, issued, option pool, fully diluted, ownership % | without it only the table's own sums and vesting are checked; say so |
| A date for vesting | the user names it, or today is used | ask when vesting matters for a past or future date |

## Steps

The script is `scripts/cap_table.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/cap_table.py"`.

1. **Check needs.** Read the header row of the CSV. If stated totals live in a deck or a document, copy them into a new summary JSON in the shape `--help` shows and tell the user what you copied.
2. **Run the check.**
   ```
   python3 scripts/cap_table.py holdings.csv --summary summary.json --as-of 2026-12-31
   ```
   Columns are found by name; when the script stops on a column, rerun with `--map shares="Shares held"` and say which mapping you used.
3. **Model a round, when asked.**
   ```
   python3 scripts/cap_table.py holdings.csv --summary summary.json --rounds rounds.csv [--pool-in-pre] --as-of 2026-12-31
   ```
   Rounds are modelled in order on top of the table as it stands. Ask whether a pool top-up sits in the pre-money share count (`--pool-in-pre`); it changes the price. Do not put a round that is already in the table into the rounds file.
4. **Report.** End state first. Then each FAIL with the computed value, the NOT VERIFIED items, fully diluted ownership, vesting lines, and for rounds the price, new shares, post-money and ownership before and after.

## Rules

- Never convert a SAFE or note without its stated investment and conversion price. A valuation cap or discount alone is not enough; ask for the conversion price the user's counsel agreed.
- Vesting is monthly straight-line after the cliff (`references/defaults.json`). A grant on another schedule will not match: report the mismatch and ask, do not bend the figures.
- Report percentages as the script prints them. Small gaps up to the stated tolerance are rounding.
- Never edit the user's table or summary. `--json` writes a new file and refuses to overwrite.
- Ownership, dilution and price are arithmetic. Do not advise on whether to accept a round or on tax treatment.

## Not for

- CAC, LTV, payback or margins → use `unit-economics`.
- Months of cash left → use `runway`.
- Formulas inside the cap table workbook → use `sheet-audit`.
- Checking an investor update's numbers against a source sheet → use `investor-update-check`.
- Reviewing a term sheet, SAFE or shareholder agreement.

## Level

- beginner: explain fully diluted shares, the cliff, and why a pool top-up in the pre-money lowers the price.
- standard: as written.
- expert: FAIL and NOT VERIFIED lines, ownership and the RESULT line. Every check runs at every level.
