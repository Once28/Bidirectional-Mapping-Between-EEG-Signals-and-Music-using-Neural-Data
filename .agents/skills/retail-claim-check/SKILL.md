---
name: retail-claim-check
description: Checks each on-pack claim (low fat, sugar free, natural, organic, recyclable) against a market rule table and the product's nutrition and packaging data, and gives every claim pass, fail or not verified with the rule used. Use when asked "can we say low fat on this pack", "do these SKUs qualify for sugar free", "is this bottle really recyclable", or before artwork with claims goes to print. Not for nutrition panel maths (use nutrition-label-check) or numbers and superlatives in marketing copy (use claim-check).
license: MIT
metadata:
  pack: cpg
  version: 0.7.0
  needs: python3
---

# Retail claim check

Produces, for every claim printed on every product, a pass, fail or not verified line naming the market, the rule id, the product's value and the limit.

## Done when

- `scripts/retail_claim_check.py` ran on the product file the user gave, and its RESULT line is reported as it printed it.
- Each failing claim is named with its SKU, the rule id, the product's value and the limit it broke.
- Claims the script could not check (no rule for that claim or market, a missing field, no form) are listed as not verified, not counted as fine.
- The reply says which rule table was used and how many of its values are marked unverified.

End in exactly one state: **pass** (every claim is supported by the data under the rule table), **fail** (a claim the data does not support), **not verified** (name the claims and what is missing), or **blocked** (no product file, no claims column, or a rule table the script cannot read).

This checks the user's product data against the rule table given. The bundled table `references/claim-rules.json` follows the shape of Regulation (EC) No 1924/2006 (nutrition claims) and Regulation (EU) 2018/848 (organic) as remembered, checked 2026-12-10 and marked verified false; its natural and recyclable rules are example house rules. It is not legal or regulatory advice; a qualified regulatory reviewer for each market signs off every claim.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| Product data | a CSV or JSON with sku, market, form, claims and the fields the rules name (fat_g, sugars_g per 100 g or 100 ml, organic_pct, artificial_additives, materials) | ask for a spec export; end as blocked |
| Rule table | the user's own market rules in the format of `references/claim-rules.json` | run with the example table and say its values are unverified examples |

## Steps

The script is `scripts/retail_claim_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/retail_claim_check.py"`.

1. **Check needs.** Find the product file. Read its header row; note which columns the rules need and which are absent.
2. **Run the check.**
   ```
   python3 scripts/retail_claim_check.py <products.csv | products.json> [--rules rules.json] [--market EU-EXAMPLE] [--out report.json]
   ```
   - Claims are separated by `;` or `|`. Materials are written `bottle=PET;cap=PP;sleeve=PVC`.
   - `--market` sets the market for rows that leave it out.
   - `--out` writes a JSON report to a new file and refuses to overwrite one.
3. **If not verified.** Name the missing field or rule per claim. Do not fill a value in from the product name or a guess; ask for the spec data or the market rule.
4. **Report.** End state first. Then each FAIL with SKU, rule id, value and limit, then the NOT VERIFIED claims, then the note on unverified rule values and that a qualified reviewer signs off.

## Rules

- Report the script's lines. Do not decide a claim by eye or soften a fail.
- Never edit the product file or the artwork. Wording changes are the user's call.
- A claim word the table has no rule for stays not verified, even if it sounds harmless ("eco friendly", "keto").
- Nutrient values are compared on the basis the table states (per 100 g or 100 ml as sold). If the data is per serving, say so and stop as not verified.
- A pass means the data meets the table, not that the claim is lawful in that market.

## Not for

- Calories, daily values, rounding and allergens on the nutrition panel → use `nutrition-label-check`.
- GTINs, units and required product attributes → use `product-data-check`.
- Numbers, superlatives and testimonials in ad or web copy → use `claim-check`.
- Price per unit across pack sizes → use `price-pack-check`.

## Level

- beginner: explain why liquid and solid limits differ and what "verified false" on a rule means.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
