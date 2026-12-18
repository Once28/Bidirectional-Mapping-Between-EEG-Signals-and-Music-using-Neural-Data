---
name: pricing-check
description: Checks a price list's plans and tiers against each other: no higher tier cheaper than a lower one, limits that never shrink, features kept going up, annual prices and stated discounts that match the maths, price per seat, and gross margin per plan. Use when asked "do my pricing tiers make sense", "check the plans before the pricing page goes live", "is the annual discount right" or after changing prices. Not for CAC or LTV (use unit-economics), testing which price won (use stat-compare) or a customer quote (use proposal-check).
license: MIT
metadata:
  pack: money
  version: 0.7.0
  needs: python3
---

# Pricing check

Produces, for a set of plans, every place the tiers contradict each other: a price ladder that goes down, a limit that shrinks, a feature a higher tier drops, an annual price or discount that does not match, and gross margin per plan.

This is arithmetic on the user's own price list, not pricing or financial advice. Whether a price is right for the market is the user's call; the script only says whether the plans are consistent.

## Done when

- `scripts/pricing_check.py` ran on the plans file, and its RESULT line is reported as it printed it.
- Each failure is named with the plans and the numbers involved.
- The reply says which tier order was used (rank column or file order) and which limit columns were checked.

End in exactly one state: **pass** (every check that applies held), **fail** (a price, limit, feature, annual price or margin floor problem), **not verified** (a price or limit could not be read; those plans are named), or **blocked** (no file, no name or monthly price column, plans in more than one currency without `--currency`).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The plans as CSV or JSON | one row per plan with a name and a monthly price | ask for it; for `.xlsx`, export the sheet to CSV, or run `sheet-audit` first if it is installed; end as blocked |
| Tier order | a rank column, or rows from lowest to highest | ask which plan is the lowest tier |

## Steps

The script is `scripts/pricing_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/pricing_check.py"`.

1. **Check needs.** Read the header row of the plans file. Limit columns are those starting with `limit_` or named with `--limit-col`.
2. **Run it.**
   ```
   python3 scripts/pricing_check.py plans.csv [--limit-col seats] [--per seats] [--margin-floor 70] [--currency USD]
   ```
   - `--map field=Column` maps a column the script did not find (name, rank, currency, monthly, annual, discount, features, cost).
   - `--per seats` lists the monthly price per seat; add `--per-unit-must-fall` only when the user wants bigger plans to be cheaper per seat.
   - `--margin-floor` is the user's own floor. The rule of thumb the script prints never fails the run.
   - `--allow-dropped` when a higher tier is meant to drop a feature (say so in the reply).
3. **Report.** End state first. Then each FAIL line with the plans and numbers, NOT VERIFIED values, notes, and the per-unit and margin tables when they ran.

## Rules

- Report the script's figures. Do not recompute discounts or margins by hand.
- Never edit the price list. The user decides how to fix a clash (raise a price, change a limit, move a feature).
- A free plan is allowed; it is checked like any other tier.
- Do not judge whether a price is too high or too low for the market. That is not a check this skill can run.

## Not for

- CAC, LTV, payback or churn → use `unit-economics`.
- Which of two prices did better in an experiment → use `stat-compare`.
- Checking a quote or proposal against the price list → use `proposal-check` (sales pack).
- Invoice maths → use `invoice-check`.

## Level

- beginner: explain why a higher tier that costs less, or a shrinking limit, confuses buyers, and how the real annual discount is worked out.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
