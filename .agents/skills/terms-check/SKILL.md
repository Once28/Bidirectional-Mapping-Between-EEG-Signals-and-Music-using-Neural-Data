---
name: terms-check
description: Checks a terms of service file against a section checklist you can edit and against the pricing file in use: refund window, trial length, cancellation timing, plan prices and currencies. Use when asked "do our terms match our pricing", "does the ToS still say 30-day refunds", "check the terms before the pricing change ships" or "is anything missing from our terms". Not for a privacy policy against the code (use privacy-match), a contract against a playbook (use contract-check) or plan tiers against each other (use pricing-check).
license: MIT
metadata:
  pack: legal
  version: 0.7.0
  needs: python3
---

# Terms check

Produces, for one terms of service file, the checklist sections that are missing and every place the terms contradict the pricing file: refund window, trial length, cancellation timing, a plan price, a currency or a billing interval.

## Done when

- `scripts/terms_check.py` ran on the terms and the pricing file, and its RESULT line is reported as it printed it.
- Each FAIL is named with the section, or with the terms' figure, the pricing file's figure and the sentence quoted.
- Rules the pricing file leaves out are named as not checked; wording the script could not find is listed as not verified.
- The reply names the checklist used and its version, and says this is a match by phrase, not legal advice.

End in exactly one state: **pass** (every checklist section is a heading and every stated rule matches), **fail** (a missing section, or a refund, trial, cancellation, price, currency or interval mismatch), **not verified** (no pricing file, cancellation wording not found, an unreadable price; say which), or **blocked** (no terms file, a .docx or .pdf not exported to text, an unreadable pricing or checklist file).

The rule set is the user's own: their checklist (default `references/required-sections.json`, version `mstack-example-2026-12-10`, an example list, not a legal standard) and their pricing file. It does not check consumer law in any country (for example statutory withdrawal periods), and it does not say whether a clause is lawful, fair or enforceable. It is not legal advice; a qualified person, such as the company's lawyer, signs off on the terms.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The terms as text | a .md, .txt or .html file | ask for it; .docx or .pdf: ask the user to export to text; end as blocked |
| The pricing file | JSON with `refund_window_days`, `trial_days`, `cancellation`, `plans` | ask for it; without it the pricing match is not verified |

## Steps

The script is `scripts/terms_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/terms_check.py"`.

1. **Check needs.** Find the terms file and the pricing file. If the pricing lives in code or a CSV, write a new pricing JSON from it in the format below, show it to the user, and say where each value came from.
   ```json
   {"currency": "USD", "refund_window_days": 14, "trial_days": 7, "cancellation": "end_of_period",
    "plans": [{"name": "Pro", "price": "12.00", "interval": "month"}]}
   ```
   `cancellation` is `end_of_period` or `immediate`; `0` days means no refunds or no trial. Leave a key out to skip that rule.
2. **Run the check.**
   ```
   python3 scripts/terms_check.py terms.md --pricing pricing.json [--checklist my-sections.json] [--dollar AUD]
   ```
   - `--checklist` takes the user's own list of sections (id, label, match patterns). Use theirs when they have one.
   - `--dollar` sets what a bare `$` means; the default reads it as USD.
   - `--sections-only` when the user wants only the section list checked.
   - `--report .mstack/terms-check.json` keeps the findings in a new file; it refuses to overwrite.
3. **Read the warnings.** A WARN means a checklist phrase appears only in body text, not as a heading: report it, it does not fail the check. NOTE lines say what was skipped (amounts in liability sentences, keys not in the pricing file, plans the terms never price).
4. **Report.** End state first. Then each FAIL with both figures and the quoted sentence, the NOT VERIFIED items, the warnings, the checklist version, and the line that a qualified person signs off.

## Rules

- Report the script's findings. Do not rewrite the terms or the pricing file, and do not say which side is right: the user decides whether the terms or the pricing changes.
- Never edit the terms. Suggested wording, if asked for, goes in the reply or a new file, marked as a draft for review.
- Do not add sections to the checklist on your own judgement of what the law requires; suggest them and let the user add them.
- A rule left out of the pricing file is not checked. Say so; do not guess the refund policy.
- The match is by phrase. Unusual wording can be missed: a not verified line means read that part by hand.

## Not for

- A privacy policy against what the app collects → use `privacy-match`.
- A contract or agreement against a clause playbook → use `contract-check`.
- Plan tiers, annual discounts and margins against each other → use `pricing-check`.
- A customer quote against the price list → use `proposal-check`.
- Filing and renewal deadlines → use `company-calendar`.

## Level

- beginner: explain what a refund window, trial and end-of-period cancellation mean for a customer, and why the terms and the checkout have to agree.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and RESULT lines. Every check runs at every level.
