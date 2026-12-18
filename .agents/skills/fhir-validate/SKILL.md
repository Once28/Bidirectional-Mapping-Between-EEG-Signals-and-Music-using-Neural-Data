---
name: fhir-validate
description: Checks FHIR R4 JSON resources and bundles for required elements, status codes, code system URLs, code shapes and references that resolve in the bundle. Use when someone asks "is this FHIR bundle valid", "why does the server reject my Observation", or before FHIR JSON or an NDJSON export goes to an API. Covers LOINC, SNOMED CT and ICD-10 code shapes. Not for HL7 v2 pipe messages (use hl7-check) or checking codes against a code list file (use code-set-check).
license: MIT
metadata:
  pack: health
  version: 0.7.0
  needs: python3
---

# FHIR validate

Produces, for a set of FHIR R4 JSON resources, every missing resourceType or required element, status code outside its required value set, wrong or malformed code system and code, bad date, and reference that does not resolve inside its bundle.

## Done when

- `scripts/fhir_validate.py` ran on every file the user gave, and its RESULT line is reported as it printed it.
- Each FAIL is named with its file, entry position, Type/id and element path.
- References the script could not resolve here (a transaction bundle pointing at the server, an absolute URL) and resource types with no rules are listed as not verified, not counted as fine.
- The reply says what was not checked: profiles, maximum cardinality, invariants, and whether a code exists in its code system.

End in exactly one state: **pass** (no problem found by these checks), **fail** (a structural, required-element, code, system, date or reference problem), **not verified** (name the references or resource types that could not be checked), or **blocked** (no FHIR JSON files, an XML file, or an unreadable rules file).

The rules are a small subset of FHIR R4 (version 4.0.1) in `references/fhir-r4-rules.json`, written from memory and marked unverified. This is a structural check, not the official HL7 validator, not a conformance claim and not clinical advice; a qualified person signs off before data is used for care or submitted to a regulator.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The resources | `.json` (a resource or a Bundle), `.ndjson`, or a folder of them | ask for a JSON export; end as blocked |
| Profile or IG rules | the user's implementation guide, if they name one | the base R4 subset is checked; say the profile was not |

FHIR XML is not read: ask for the JSON form of the same resources.

## Steps

The script is `scripts/fhir_validate.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/fhir_validate.py"`.

1. **Check needs.** Find the files. Do not open large bundles by hand; the script reads them.
2. **Run the check.**
   ```
   python3 scripts/fhir_validate.py <file.json | file.ndjson | folder> [--strict-refs] [--rules rules.json]
   ```
   - In transaction, batch, searchset and history bundles an unresolved `Type/id` may live on the server, so it is not verified. `--strict-refs` makes it fail, for a bundle meant to stand alone. A conditional reference (`Patient?identifier=...`) in a transaction or batch is resolved by the server: not verified, and its query is not printed.
   - `--rules` takes the user's copy of the rules file, for elements their profile makes required or code systems they use. `references/fhir-r4-rules.json` shows the format.
3. **Read the output.** FAIL lines decide the result. NOT VERIFIED lines are reported by name. WARN lines (a code system not in the rules, a code with no system) and INFO lines (references in a resource outside a bundle) are listed, not counted as failures.
4. **Report.** End state first. Then each FAIL with its location and what the script expected, the NOT VERIFIED items, the warnings, and the line on what was not checked.

## Rules

- Report the script's findings. Do not add or drop findings by reading the JSON by eye.
- Never edit the user's resources. Suggest the fix (the right system URL, the missing element); the user makes it.
- Do not quote names, identifiers, addresses or birth dates from the files in the reply. The script prints paths, codes and references only; keep it that way. To check a file for identifiers before sharing it, use `phi-scan`.
- A well-formed code is not a real code. Whether E11.9 exists in this year's ICD-10-CM is `code-set-check`'s job.
- An unknown code system is a warning, not a pass of its codes: say they were not checked.

## Not for

- HL7 v2 messages (MSH|^~\&, segments and fields) → use `hl7-check`.
- Whether codes exist in a stated code-set version → use `code-set-check`.
- Finding names, dates of birth or record numbers before sharing → use `phi-scan`.
- Plain rules on a CSV (not null, unique, ranges) → use `data-check`.
- A running FHIR server against its OpenAPI contract → use `api-check`.

## Level

- beginner: explain what a Bundle, a Reference and a code system URL are, and why `http://www.loinc.org` is not the same system as `http://loinc.org`.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
