---
name: code-set-check
description: Checks ICD-10, SNOMED CT or LOINC codes in a CSV are well formed and in your code list of the stated version, listing unknown, malformed and inactive codes by line. Use when someone asks "are these diagnosis codes valid", "check the LOINC codes against our 2.80 table", "any bad ICD-10 codes before we submit the claims" or after a code-set version change. Not for de-identifying data (use phi-scan), FHIR resources (use fhir-validate) or plain column rules (use data-check).
license: MIT
metadata:
  pack: health
  version: 0.7.0
  needs: python3, a code list file of the version the data should use
---

# Code set check

Produces, for the code columns of a dataset, every malformed code, every code not in the user's code list, and every code the list marks inactive, each with its line and column, plus counts.

## Done when

- `scripts/code_set_check.py` ran on the dataset with `--system`, `--codes` and `--version`, and its RESULT line is reported as it printed it.
- Each malformed, unknown and inactive code is named with its line, column and reason, and the counts are given.
- The code list's system and version are reported, and a list that states no version, or no list at all, is named as not verified.
- The reply says the check is against the list the user supplied, not an official release the script downloaded.

End in exactly one state: **pass** (every code well formed and in the list of the stated version), **fail** (a malformed, unknown or inactive code), **not verified** (no code list, a list that states no version, or no codes in the column; name which), or **blocked** (no dataset, no code column, an unknown system, a list for another system or version, or a report file that already exists).

The rule set is the user's code list for the version they state (ICD-10-CM fiscal year, SNOMED CT release date, LOINC version) plus the format rules in `references/code-formats.json`, written from each system's published structure and not yet checked against the primary source (`verified: false`). A pass says the codes exist in that list. It does not say a code is the right one for a patient or a claim. It is not clinical, coding or billing advice; a certified coder or other qualified person signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The dataset | a .csv or .tsv with a code column | ask for an export; a spreadsheet is exported to CSV first |
| The code list | a .txt, .csv or .json of the version the data should use | without it only the format is checked and existence is not verified; ask for the list |
| The version | the version the data should use (2026, 2.80, 2026-09-01) | ask; without it the list's own version is used and stated |

`references/example-code-list.json` shows the list format. Its codes are a made-up subset, not an official release; the user supplies the real list (CMS ICD-10-CM files, their SNOMED CT release, the LOINC table), since some of these need a licence.

## Steps

The script is `scripts/code_set_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/code_set_check.py"`.

1. **Check needs.** Find the dataset and the code list. Read the dataset's header row only; do not print rows into the reply.
2. **Run the check.**
   ```
   python3 scripts/code_set_check.py <data.csv> --system icd10cm|icd10|snomed|loinc --codes <list> --version <version> [--column <name>] [--out findings.csv]
   ```
   - Code columns are found by name (dx_code, icd10, snomed_code, loinc). If the script is blocked on columns, it prints the ones it saw: pass `--column` and say which was used.
   - A cell may hold several codes separated by `|` or `;`.
   - `--out` writes every finding to a new CSV and refuses to overwrite.
3. **If blocked on the version.** The list is for another version than the one stated. Ask which version the data should use, or for the matching list. Do not rerun without `--version` to make it pass.
4. **Report.** End state first. Then the counts, each FAIL line (malformed, unknown, inactive) with line and column, the NOT VERIFIED items and the warnings (lower-case codes).

## Rules

- Report the script's findings. Do not decide by eye that a code is real, and do not suggest a replacement code as if it were checked.
- Never edit the dataset or the code list. Corrections are the user's, in their own system.
- An unknown code is a finding even when it looks plausible: it may be from another version, so say which list was used.
- A list with no stated version stays not verified; ask for the version rather than assuming the latest.
- ICD-10-CM and WHO ICD-10 differ; when the column name does not say which, ask.

## Not for

- Finding names, dates or record numbers before sharing data → use `phi-scan`.
- FHIR resources, their code system URLs and references → use `fhir-validate`.
- HL7 v2 message structure and segments → use `hl7-check`.
- Not-null, unique or range rules on any CSV → use `data-check`.
- Choosing the right code for a diagnosis, or billing advice.

## Level

- beginner: explain the difference between a malformed code (wrong shape or check digit) and an unknown one (right shape, not in this version's list), and why the version matters.
- standard: as written.
- expert: the counts, the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
