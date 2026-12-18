---
name: proposal-check
description: Checks a sales quote or proposal against your price list: every SKU listed, discounts within each product's limit or floor, line, tax and total maths, an expiry date that has not passed, and payment terms present. Use when asked "check this quote before I send it", "is this discount allowed", "do the numbers in the proposal add up", or before a quote goes to a customer. Not for invoices already issued (use invoice-check), plan and tier design (use pricing-check) or deal stages and forecasts (use pipeline-check).
license: MIT
metadata:
  pack: sales
  version: 0.7.0
  needs: python3
---

# Proposal check

Produces, for one or more quotes, every line whose SKU, price or discount breaks the price list, every line, tax or total that does not add up, and missing or passed expiry dates and payment terms.

## Done when

- `scripts/proposal_check.py` ran on the quote with the user's own price list, and its RESULT line is reported as printed.
- Each failure is named with the quote number, the line and the expected value or limit.
- Discounts the script could not judge (no limit known) are listed as not verified, not called fine.
- Any discount accepted with `--approved-discount` is reported as approved, with who signed it off if the user said.

End in exactly one state: **pass** (SKUs, prices, discounts, maths, expiry and terms all check out), **fail** (a SKU not on the list, a discount over its limit or below the floor, wrong maths, an expired or missing expiry, no payment terms, a currency mismatch), **not verified** (name the lines and what could not be checked), or **blocked** (no price list, no quote lines found, a currency that cannot be told).

This is arithmetic against the price list the user gives. It does not review contract wording and is not legal advice.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The quote | a .csv of lines, a .json quote, or a .md proposal with a pipe table | ask for it; a .docx or .pdf is exported to one of these first; end as blocked |
| The price list | a CSV with sku, list_price and currency (floor_price, max_discount_percent optional) | ask for it; never invent list prices; end as blocked |

## Steps

The script is `scripts/proposal_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/proposal_check.py"`.

1. **Check needs.** Find the quote and the price list.
2. **Run the check.**
   ```
   python3 scripts/proposal_check.py <quote.csv|.json|.md> --price-list prices.csv [--as-of YYYY-MM-DD]
   ```
   - `--max-discount N` gives a limit to SKUs that have none on the price list. Use it only when the user states their discount policy.
   - `--approved-discount N` accepts discounts up to N% as signed off. Use it only when the user says the deal was approved.
   - `--currency USD` when the price list mixes currencies and the quote does not say one.
   - `--map sku="Product code"` when a column is not found; say which mapping was used.
3. **Report.** End state first. Then each FAIL with the quote, line and expected value, the NOT VERIFIED items, warnings (a price above list), and the expiry date.

## Rules

- Report the script's numbers. Do not recompute totals by hand or correct the quote in the reply.
- Never edit the quote or the price list. The user fixes the quote in their own tool.
- A discount with no known limit stays not verified. Do not guess the company's discount policy.
- A price above list is a warning, not a failure: it may be intended.
- Expiry is judged on `--as-of` (today by default). Say which date was used.

## Not for

- Invoices already sent: numbering, tax and due dates → use `invoice-check`.
- Whether the plans and tiers themselves make sense → use `pricing-check`.
- Deal stages, stale deals and the forecast → use `pipeline-check`.
- Contract clauses, liability or legal review.
- Proofreading the proposal's prose.

## Level

- beginner: explain list price, floor price and maximum discount, and why an expired quote matters.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
