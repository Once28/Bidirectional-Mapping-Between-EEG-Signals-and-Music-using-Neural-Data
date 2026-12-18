---
name: card-data-scan
description: Scans code, logs and data files for card numbers (Luhn-valid PANs with known prefixes) and CVV or CVC values, logged or stored, never printing a full number. Use when asked "are there card numbers in our logs", "did we store the CVV anywhere", before a PCI review, or after card data may have leaked into an export. Masked numbers pass; test cards are listed apart. Not for API keys or passwords in a change (use secure), personal data in seed files (use test-data) or webhook signatures (use webhook-replay).
license: MIT
metadata:
  pack: payments
  version: 0.7.0
  needs: python3
---

# Card data scan

Produces, for a set of files or folders, every primary account number (PAN) and card verification code found in code, logs and data, each with its file and line, plus the known test cards and masked numbers listed apart, and the files that could not be scanned.

## Done when

- `scripts/card_scan.py` ran on every path the user named, and its RESULT line is reported as it printed it.
- Each finding is given with its file, line and kind (PAN, CVV value, CVV logged, CVV stored, mask that shows too much), with the number masked as the script printed it.
- Test card numbers are reported apart from findings, and files the script could not read (PDFs, spreadsheets, archives, binary, too large) are listed as not verified, not counted as clean.
- The reply says the check is a pattern scan against PCI DSS v4.0.1 rules as remembered, not a PCI assessment.

End in exactly one state: **pass** (no PAN and no CVV in the scanned files; test cards and masked numbers may be listed), **fail** (a PAN, a CVV value, a CVV in a log call or a schema column, or a mask showing more than the first 6 and last 4 digits), **not verified** (name the files that could not be scanned and why), or **blocked** (a path that does not exist, or nothing to scan).

Rule set: PCI DSS v4.0.1, requirements 3.3.1 (no verification code kept after authorization) and 3.4.1 (masking), with the numbers written from memory in `references/rules.json` (verified false). This is not compliance or legal advice; a qualified security assessor (QSA) or the user's compliance lead signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The paths | folders or files the user names (repo, log folder, export) | ask which; end as blocked |
| Text form | PDFs, .xlsx, archives and databases are not read | ask for a CSV or text export; those files stay not verified |

## Steps

The script is `scripts/card_scan.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/card_scan.py"`.

1. **Check needs.** Confirm the paths exist. Do not open log or export files by hand to look for numbers: the script masks what it prints, a manual read does not.
2. **Run the scan.**
   ```
   python3 scripts/card_scan.py <path> [more paths] [--exclude "*/vendor/*"] [--fail-on-test] [--out .mstack/card-scan.json]
   ```
   - `--fail-on-test` for production logs and exports, where even a test card should not appear.
   - `--exclude` only for paths the user names; the script prints how many files it left out.
   - `--out` writes a new JSON report and refuses to overwrite one.
   - `--max-bytes` raises the size limit (default in `references/rules.json`).
3. **If not verified.** Name each unscanned file and its reason. Ask for a text export (CSV from a spreadsheet, `pdftotext` output) and scan that; do not call those files clean.
4. **Report.** End state first. Then each FAIL line as printed (masked), the TEST lines apart, the masked count, the NOT VERIFIED files, and the note that prefix and test-card lists are example sets.

## Rules

- Never print, quote or copy a full card number or CVV value into the reply, a file or a commit message. Use the script's masked form.
- Never edit, redact or delete the user's files. Say where the data is; cleaning logs and rotating cards is the user's decision, with `safe-delete` for removal if installed.
- A test card in a test folder is information. The same number in a production log or export is a finding: suggest `--fail-on-test` there.
- A number the script did not flag is not proof of absence: the prefix list is a small example set. Say so when the user relies on a pass.
- Card numbers found in data that left the company (an export sent out, a public log) are a possible incident: tell the user to follow their incident process; do not decide it for them.

## Not for

- API keys, passwords or tokens in a change → use `secure`.
- Real personal data in fixtures or seed files → use `test-data`.
- Webhook signature, duplicate or out-of-order handling → use `webhook-replay`.
- Repeated charges for one idempotency key → use `idempotency-check`.
- Matching captures to settlement reports → use `settlement-reconcile`.

## Level

- beginner: explain PAN, CVV, the Luhn check, why masking keeps at most first 6 and last 4, and why test cards are separate.
- standard: as written.
- expert: the FAIL, TEST and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
