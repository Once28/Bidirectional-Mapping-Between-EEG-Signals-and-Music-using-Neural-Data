---
name: label-claim-check
description: Checks drug promo copy against approved label claims: flags claims with no close approved match, changed numbers, superlatives ("best", "only"), off-label indications and missing safety text. Use when promo copy, a detail aid, an email or a web page for a medicine needs checking against approved claims, or someone asks "is this on-label" or "can we say this about the drug". Not for general marketing claims and stats (use claim-check) or adverse event case files (use pv-case-check).
license: MIT
metadata:
  pack: pharma
  version: 0.7.0
  needs: python3, the copy as .txt .md or .html, an approved claims file (.csv or .json)
---

# Label claim check

Produces, for one piece of promotional copy, each claim sentence matched to an approved claim (or not), every number and superlative the approved wording does not support, every condition outside the approved indications, and every required safety statement missing from the copy.

## Done when

- `scripts/label_claim_check.py` ran on the copy and the approved file the user gave, and its RESULT line is reported as printed.
- Each FAIL is named with the sentence and the approved claim, indication or safety id it was checked against.
- REVIEW lines (close paraphrases that passed, with the words the approved claim lacks) are listed for the reviewer, not hidden.
- Anything the script could not check (no indication rows, no safety rows) is reported as not verified.
- The reply says the rule values in `references/claim-rules.json` are mstack defaults, not verified against a primary source.

End in exactly one state: **pass** (every claim within threshold, numbers and superlatives supported, all safety statements present), **fail** (an unapproved claim, a changed number, a superlative, a flipped negation, an unapproved or broadened indication, a missing safety statement), **not verified** (say which check had nothing to compare with), or **blocked** (no copy, no approved claims, a file the script cannot read).

Rule set: the user's own approved claims, indications and safety text, with thresholds and word lists from `references/claim-rules.json` (dated 2026-12-10, unverified), modelled on the consistency-with-label and fair-balance principles of US prescription drug advertising rules (21 CFR 202.1(e)). It compares wording only; it does not judge whether a claim is true or whether the overall impression is balanced. This is not regulatory, medical or legal advice; a qualified regulatory, medical and legal reviewer signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The copy | a .txt, .md or .html file | ask for an export of the copy; end as blocked |
| Approved file | CSV with columns `id,type,text` (type `claim`, `indication` or `safety`), or the same as JSON | ask for the approved claims list and label safety text; end as blocked |

A PDF or Word file is not read: ask for the text saved as .txt or .md.

## Steps

The script is `scripts/label_claim_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/label_claim_check.py"`.

1. **Check needs.** Find the copy and the approved file. Read the approved file's header only.
2. **Run the check.**
   ```
   python3 scripts/label_claim_check.py <copy.md> --approved <approved.csv> [--rules rules.json] [--report new-file.json]
   ```
   - `--rules` takes the user's own thresholds and word lists in the format of `references/claim-rules.json`.
   - `--report` writes the findings to a new JSON file; the script refuses an existing path.
3. **If blocked.** Say what is missing (the copy, claim rows, a text column) and what the file should hold.
4. **Report.** End state first. Then each FAIL with its sentence and id, the REVIEW lines, the NOT VERIFIED items, and the note that the rule values are unverified mstack defaults.

## Rules

- Report the script's findings. Do not rewrite the copy into approved wording unless asked, and then mark the rewrite as a draft for the reviewer.
- A sentence that means the same as an approved claim in other words still fails here. Say so, and leave the call to the reviewer.
- A superlative or number in the copy that the approved claim lacks is a fail, even if the user says the data supports it: the approved file is the reference.
- Never edit the copy or the approved file.
- No indication or safety rows means not verified for that check, never a pass.

## Not for

- Numbers, superlatives and testimonials in general marketing text → use `claim-check`.
- Adverse event or pharmacovigilance case exports → use `pv-case-check`.
- Audit trails, validation evidence or batch records → use `audit-trail-check`, `validation-pack` or `batch-record-check`.
- Writing new promotional copy or deciding what a label should say.

## Level

- beginner: explain what fair balance and an approved indication mean, and why a paraphrase goes to a reviewer.
- standard: as written.
- expert: the FAIL, REVIEW and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
