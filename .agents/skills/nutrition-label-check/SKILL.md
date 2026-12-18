---
name: nutrition-label-check
description: Checks a nutrition panel's maths: calories from fat, carbs and protein (4/9/4), percent daily values against a dated table, rounding, and allergens in the ingredients but not declared. Use when someone asks "does this nutrition facts panel add up", "are the %DV right", "is 2.3 g fat allowed on the label", or "did we miss an allergen". Not for on-pack claims such as low fat or sugar free (use retail-claim-check) or GTINs and product feed fields (use product-data-check).
license: MIT
metadata:
  pack: cpg
  version: 0.7.0
  needs: python3
---

# Nutrition label check

Produces, for each nutrition label, every calorie figure, percent daily value, rounded value and allergen statement that does not match the numbers and ingredients on the same label.

## Done when

- `scripts/nutrition_label_check.py` ran on every label the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with the product, the nutrient and the expected value the script printed.
- The rule sets used (daily value table, rounding set, allergen set) are named with their version, and the reply says they are unverified examples unless the user supplied their own.
- Anything the script could not check (a nutrient with no daily value, no ingredient list, an unreadable value) is listed as not verified, not counted as fine.

End in exactly one state: **pass** (calories, %DV, rounding and allergens all check out), **fail** (calories outside the tolerance, a wrong %DV, a declared value the rounding rules cannot produce, an allergen in the ingredients that is not declared), **not verified** (name the labels and what could not be checked), or **blocked** (no labels file, unreadable JSON, an unknown table or rule set).

The shipped tables are examples modelled on US FDA 21 CFR 101.9 (daily values as revised in 2016, rounding bands) and the US major food allergens (FALCPA plus sesame, 2023), written from memory and marked unverified. This is arithmetic against those tables, not regulatory advice; a qualified regulatory or food-safety person signs off the label.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The labels | a JSON file: one label, a list, or `{"labels": [...]}` with `declared`, `percent_dv`, `ingredients`, `contains` | ask for the panel values; if they come as a spec sheet, copy the numbers into that shape and say so; end as blocked if none |
| Your market's tables | `--dv-file`, `--rules-file`, `--allergen-file` in the format of `references/` | without them the example US tables are used and the result says so |

## Steps

The script is `scripts/nutrition_label_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/nutrition_label_check.py"`.

1. **Check needs.** Find the labels file. If the user gave a table or a photo transcript instead, write a new labels JSON next to it (never over their file) and tell them its path.
2. **Run the check.**
   ```
   python3 scripts/nutrition_label_check.py labels.json [--table US-2016-adult] [--rules US-FDA-101.9] [--allergens US-FALCPA-2023]
   ```
   - Unrounded lab or recipe values go in `analysed`; then rounding is checked against them and calories use them.
   - `--kcal-tolerance-pct` and `--kcal-tolerance` set how far declared calories may sit from 4/9/4; the defaults in `references/energy-factors.json` are mstack settings, not a legal limit.
   - Another market: pass the user's own files with `--dv-file`, `--rules-file`, `--allergen-file`. Do not edit the shipped examples into a market's rules from memory.
3. **If blocked on a table name.** The script prints the names it knows. Ask which one the label follows, or for the user's file.
4. **Report.** End state first. Then each FAIL with product, nutrient and expected value, the NOT VERIFIED items, the WARN lines (allergens declared but not found, unknown allergen names), and the rule sets used.

## Rules

- Report the script's numbers. Do not recompute a percentage by eye or correct a figure in the reply.
- Never edit the user's label file or artwork. Corrections are theirs.
- An allergen found in the ingredients but not declared is a fail even if the user says the supplier confirmed it is absent: say so and let them decide.
- The allergen words are a short example list. A pass on allergens means none of those words appeared, not that the product is allergen-free; say that when the ingredients have sub-ingredients or flavourings.
- A nutrient with no daily value in the table stays not verified. Do not look one up and fill it in.

## Not for

- On-pack claims such as low fat, sugar free, natural or organic → use `retail-claim-check`.
- GTIN check digits, units and required feed attributes → use `product-data-check`.
- Price per unit across pack sizes → use `price-pack-check`.
- Plain rules on any CSV → use `data-check`.
- Designing the panel layout or deciding which nutrients a market requires.

## Level

- beginner: explain what a daily value is, why declared values are rounded, and why calories from 4/9/4 rarely match exactly.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and RESULT lines and the rule sets used. Every check runs at every level.
