---
name: contract-check
description: Checks a contract (Markdown or text) against a playbook JSON: missing clauses, risky clauses, party names, defined terms, dates and notice periods. Use when someone asks "check this contract against our playbook", "is anything risky in this vendor agreement" (unlimited liability, auto-renewal, exclusivity, non-compete), "does this NDA have a governing law clause", or before signing. Not for privacy policies (use privacy-match), terms of service (use terms-check) or a sales proposal (use proposal-check).
license: MIT
metadata:
  pack: legal
  version: 0.7.0
  needs: python3
---

# Contract check

Produces, for one contract, the playbook clauses it lacks, the risky clauses it contains with their line numbers, the party names and defined terms that are not used consistently, and the dates and notice periods that contradict each other.

## Done when

- `scripts/contract_check.py` ran on the contract with the playbook the user named (or the example, said out loud), and its RESULT line is reported as it printed it.
- Each FAIL is named with its clause id or line number and the text the script quoted.
- Every NOT VERIFIED item (no parties preamble, an ambiguous date such as 03/04/2026) is listed as not checked, not counted as fine.
- The reply names the playbook used and says this is a rule check, not legal advice.

End in exactly one state: **pass** (required clauses present, no failing risky clause, parties, terms, notices and dates consistent), **fail** (a missing clause, a risky clause the playbook fails on, an undefined party role word, a party name with a different suffix, a term defined twice, words and digits that disagree, two notice periods for the same purpose, an impossible or clashing date), **not verified** (name what could not run), or **blocked** (no contract, a .docx or .pdf not yet exported to text, an unreadable playbook).

The rule set is the user's own playbook JSON. The bundled `references/playbook-example.json` (version example-2026-12-10) is made up: it is not a law, a regulator's rule or a firm's standard, and every entry is marked `verified: false`. The check matches words and patterns; it does not read meaning or decide enforceability in any jurisdiction. It is not legal advice; a qualified lawyer signs off before anyone signs the contract.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The contract as text | a `.md` or `.txt` file | ask the user to export the .docx or .pdf to text; end as blocked |
| A playbook | the user's playbook JSON | run with the example and say so; offer to start their own from it |

## Steps

The script is `scripts/contract_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/contract_check.py"`.

1. **Check needs.** Find the contract file and the playbook. Ask which playbook if there are several; do not merge them.
2. **Run the check.**
   ```
   python3 scripts/contract_check.py <contract.md> [--playbook playbook.json] [--json-out .mstack/contract-check.json]
   ```
   - Without `--playbook` the example is used and the output says so. Say it in the reply too.
   - `--json-out` writes the findings to a new file and refuses to overwrite one.
3. **If blocked.** Say what is missing (the file, a text export, a valid playbook or regular expression) and stop.
4. **Report.** End state first. Then each FAIL with its line, the WARN lines (risky clauses the playbook only warns on, terms defined and never used), and the NOT VERIFIED items. Close with the playbook name and that a lawyer signs off.

## Playbook format

`references/playbook-example.json` shows the shape: `required_clauses` (id, headings, phrases), `risky_clauses` (id, regex patterns, exceptions, severity fail or warn), `party_roles` (role words such as Client or Vendor) and `notice_days` (min and max). Each entry may carry `value`, `source`, `checked` and `verified`. To change what counts as risky, the user edits their playbook; the reply does not overrule it.

## Rules

- Report the script's findings. Do not add clauses it did not flag as if they were checked, and do not drop ones it did.
- Never edit the contract or suggest the user sign it. Redlines are the user's or their lawyer's to make.
- A risky clause found is a fact about the text against the playbook, not a judgement that the deal is bad. Say which playbook rule matched.
- An ambiguous date stays not verified. Do not guess the day and month order.
- Any reading of what a clause means beyond the script's output is labelled as an opinion and is not advice.

## Not for

- Whether a privacy policy matches what an app collects → use `privacy-match`.
- Terms of service against pricing and refund rules → use `terms-check`.
- Filing, licence and renewal deadlines from a CSV → use `company-calendar`.
- A sales proposal's prices and scope → use `proposal-check`.
- Drafting, negotiating or signing a contract.

## Level

- beginner: explain what each risky clause type usually means for the user and why a defined term used two ways matters.
- standard: as written.
- expert: the FAIL, WARN and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
