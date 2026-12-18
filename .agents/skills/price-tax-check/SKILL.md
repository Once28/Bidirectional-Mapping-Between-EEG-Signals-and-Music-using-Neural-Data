---
name: price-tax-check
description: Checks orders exported from a store (CSV or JSON) for line prices, line and order discounts, discount codes, shipping and free-shipping thresholds, tax per line or per order, rounding and totals against the rates and rules you state. Use when someone asks "are the cart totals right", "is tax being charged correctly", "did the coupon take off the right amount", or before a pricing or tax change goes live. Not for product data gaps (use catalog-check), feed fields (use feed-check) or a live checkout run (use order-flow-test).
license: MIT
metadata:
  pack: commerce
  version: 0.7.0
  needs: python3
---

# Price and tax check

Produces, for a set of exported orders, every line, subtotal, discount, shipping charge, tax amount and total that does not agree with the store's stated rates and rules, with the expected value beside it.

## Done when

- `scripts/price_tax_check.py` ran on every order the user gave, with their rules file, and its RESULT line is reported as it printed it.
- Each failure is named with its order id, the stated value and the expected value.
- Orders the script could not check (a tax class with no rate, a code or shipping method not in the rules, an unreadable amount) are listed as not verified, not counted as fine.
- The reply says the maths was checked against the user's stated rates and rules only.

End in exactly one state: **pass** (lines, discounts, shipping, tax and totals agree with the rules), **fail** (a wrong line, subtotal, discount, shipping charge, tax or total, tax rounded the other way, too many decimals, mixed currencies, a negative total), **not verified** (name the orders and what could not be checked), or **blocked** (no orders found, columns the script cannot map, an unreadable rules file).

This is arithmetic on the user's own orders against the rates they state. It does not say whether a rate is the legally right one for a product or a place, or which rounding a tax authority requires. It is not tax or legal advice; a qualified person signs off on the rates and rules.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The orders | a CSV with one row per order line (order columns repeated), or a JSON file or folder of orders with a `lines` list | ask for an order export; end as blocked |
| The rules | a rules file in the format of `references/rules-example.json`, or a tax rate column on each line | without rules, tax classes, discount codes and shipping stay not verified; ask for the store's settings |

## Steps

The script is `scripts/price_tax_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/price_tax_check.py"`.

1. **Check needs.** Find the order export and the rules. Read the export's header row only.
2. **Write the rules file if there is none.** Copy the shape of `references/rules-example.json` into a new file in the user's project (never over theirs) with the values the user states: tax rates per class and region, prices with or without tax, per-line or per-order tax rounding, whether order discounts come off before tax, whether shipping is taxed, shipping methods with prices and free-shipping thresholds, discount codes. Every value in the example is made up. Ask for any value the user has not given; do not fill one in from memory.
3. **Run the check.**
   ```
   python3 scripts/price_tax_check.py <orders.csv | orders.json | folder> --rules <rules.json> [--prices-include-tax] [--decimals 2] [--tolerance 0.01]
   ```
   - Decimals per currency come from `references/currency-decimals.json` (a small example set); `--decimals` overrides.
   - Under a stated `tax_rounding` of `line` or `order`, tax is compared to the cent; with `either`, one unit of rounding is accepted and the matching way is listed.
4. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map order_id="Order #" --map total="Grand Total"`, and run again. Say which mapping was used.
5. **Report.** End state first. Then each FAIL with the order id and the expected value, the NOT VERIFIED items, and warnings. Name the rules file used.

## Rules

- Report the script's numbers. Do not recompute a total by eye or correct a figure in the reply.
- Never edit the export or the store. Fixes go into the store's settings, by the user.
- A tax class, discount code or shipping method missing from the rules stays not verified. Do not guess a rate or a price.
- A one-cent tax gap on an order with an order discount can come from how the store spreads the discount over lines. Say so, and offer a rerun with `tax_rounding` set to `either` or `--tolerance`; do not drop the finding.
- Sample a spread of orders: with and without codes, below and above the free-shipping amount, each tax class and region.

## Not for

- Missing titles, prices, images or duplicate SKUs in the catalog → use `catalog-check`.
- Google Merchant or Meta feed fields and formats → use `feed-check`.
- Placing test orders through a running checkout → use `order-flow-test`.
- Invoices sent to clients → use `invoice-check`.
- Whether a price or margin is right for the business → use `pricing-check`.

## Level

- beginner: explain per-line and per-order tax rounding with one worked order, and what "prices include tax" changes.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
