---
name: policy-rule-check
description: Checks a rating or underwriting rule table so every combination of age or sum insured bands and keys like region and cover matches exactly one rule, listing each gap, overlap and broken band. Use when someone asks "are there gaps in my rule table", "do any age bands overlap", "does every customer hit exactly one rate", or before a rule table goes live. Not for checking calculated premiums against expected results (use rating-test) or plain data rules on any CSV (use data-check).
license: MIT
metadata:
  pack: insurance
  version: 0.7.0
  needs: python3
---

# Policy rule check

Produces, for one rule table, every combination of key values that no rule matches (a gap), every combination two or more rules match (an overlap), and every rule whose band or value is broken.

## Done when

- `scripts/policy_rule_check.py` ran on the user's rule table, and its RESULT line is reported as it printed it.
- Each gap is named by its key values (for example "cover plus, region south, age 41 to 44").
- Each overlap is named with the rule ids that both match.
- The full range of every band and the value list of every key came from the user (a spec file or flags), or the reply says which edges were not verified.

End in exactly one state: **pass** (every combination matches one rule), **fail** (a gap, an overlap, a band with min above max, a value outside the declared list, a duplicate rule id), **not verified** (a range or value list taken from the rules themselves, an unreadable bound, too many combinations), or **blocked** (no file, no rules, no key columns found).

This checks the table's own logic only. It does not compare rates with a filed rate plan or any regulator's rules, and it is not actuarial or legal advice; a qualified person (the product's actuary or underwriting owner) signs off on the table.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The rule table | a CSV, one row per rule, bands as `<name>_min` and `<name>_max` columns | ask for an export from the rating tool; end as blocked |
| Full ranges and value lists | a spec file, or the user states them | without them the edges are not verified; ask for them |

A spreadsheet (.xlsx) is not read directly: export the rule sheet to CSV first.

## Steps

The script is `scripts/policy_rule_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/policy_rule_check.py"`.

1. **Check needs.** Find the rule table. Read its header row only; which columns are bands (`age_min`, `age_max`), which are keys (region, cover) and which are results (premium, rate).
2. **Get the ranges.** Ask, or take from the user's message, the full range of each band (ages 18 to 80) and the full list of each key (regions north, south, east). Ask how band edges work if it is not clear: does 18-25 include 25 (inclusive), or does 0-500000 stop just below 500000 (exclusive)?
3. **Run the check.**
   ```
   python3 scripts/policy_rule_check.py rules.csv --spec spec.json
   python3 scripts/policy_rule_check.py rules.csv --band age=18:80 --key region=north,south --key cover=basic,plus
   ```
   - `--upper exclusive` for bands that stop below their max; `--step` for the smallest unit under inclusive bounds (default 1; 0.01 for money).
   - `references/example-spec.json` shows the spec format; its ranges are made up.
   - Wildcards `*`, `any`, `all` or a blank cell mean every value; `north|south` means both.
   - `--out findings.csv` writes every finding to a new file; it refuses to overwrite one.
4. **If blocked on columns.** The script prints the columns it saw. Name the id with `--id` and the keys with `--key`, and run again.
5. **Report.** End state first. Then each gap and overlap as the script printed it, broken rules, warnings, and every NOT VERIFIED line.

## Rules

- Report the script's findings. Do not work out coverage by reading the table by eye.
- Never edit the rule table or suggest new band edges as if they were decided; the fix is the user's call.
- A range or value list guessed from the rules stays not verified. Do not invent the product's limits.
- When the script warns that bands end where the next starts, ask which bound style the rating tool uses before calling the overlaps real.
- Two overlapping rules with the same result are still an overlap: say so, and note that the result is the same.

## Not for

- Premiums from a rating engine against expected results per test case → use `rating-test`.
- Claim fields, documents and date order → use `claim-completeness`.
- Not-null, unique or range rules on any CSV → use `data-check`.
- What changed between two versions of a rule table → use `data-diff`.

## Level

- beginner: explain what a gap and an overlap mean for a quote (no price, or two prices), and inclusive against exclusive band edges.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
