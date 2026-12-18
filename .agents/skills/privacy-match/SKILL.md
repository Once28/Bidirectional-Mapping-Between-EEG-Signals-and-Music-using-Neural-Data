---
name: privacy-match
description: Checks that a privacy policy names every SDK, third-party host and personal data field the app's code uses, and flags "we do not collect" claims the code contradicts. Use when someone asks "does our privacy policy match what the app does", before an app store or launch review, or after adding analytics, Sentry, Stripe or a new form. Not for terms of service, pricing or refund wording (use terms-check), contracts (use contract-check) or secrets in code (use secure).
license: MIT
metadata:
  pack: legal
  version: 0.7.0
  needs: python3, the policy as .md, .txt or .html, the app's source folder
---

# Privacy match

Produces, for one privacy policy and one source folder, the vendors, third-party hosts and personal data the code uses that the policy does not name, and every policy sentence that denies something the code does, each with the file and line.

## Done when

- `scripts/privacy_match.py` ran on the policy and the source folder the user named, and its RESULT line is reported as printed.
- Each FAIL is reported with what was found, where (file:line) and, for a contradiction, the policy sentence quoted.
- Files the script could not read (minified, over 1 MB, not text) are listed as not verified, not counted as fine.
- The reply says which reference lists were used (`references/vendors.json`, `references/data-fields.json`, example sets checked 2026-12-10, unverified) and that only their patterns are looked for.
- The reply says this compares two texts only: it does not check the policy against GDPR, CCPA or any other law, it is not legal advice, and a qualified person signs off the policy.

End in exactly one state: **pass** (everything found is named, nothing contradicted; "nothing found" is a pass with that reason), **fail** (something found is not named, or the policy denies it), **not verified** (name the files that could not be read), or **blocked** (no policy, a policy that is PDF or Word or near empty, no source files, or a report file that already exists).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The policy | a .md, .txt or .html file | ask for it; a PDF or Word file has to be exported to text first; end as blocked |
| The source | the app's folder with code or dependency files | ask for the path; end as blocked |
| The app's own hosts | the domains the app itself runs (api.myapp.com) | without them those hosts show as unnamed third parties; ask, then pass `--first-party` |

## Steps

The script is `scripts/privacy_match.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/privacy_match.py"`.

1. **Check needs.** Find the policy file (often `PRIVACY.md`, `privacy.html`, `app/privacy/page.mdx` exported to text) and the source folder. Do not read every source file by hand; the script does that.
2. **Run the check.**
   ```
   python3 scripts/privacy_match.py <policy> <source folder> [--first-party myapp.com] [--exclude 'tests/*'] [--out .mstack/privacy-match.json]
   ```
   - `--first-party` (repeatable) marks the app's own hosts and their subdomains.
   - `--exclude` (repeatable glob) skips folders such as test fixtures or vendored bundles.
   - `--vendors` and `--fields` add the user's own entries in the format of the two reference files.
   - `--out` writes the findings as JSON to a new file; it refuses to overwrite.
3. **If a host is the app's own.** A FAIL for a host the user says they run is not a finding: run again with `--first-party <domain>` and say so.
4. **If not verified.** Minified or bundled files cannot be read line by line. Say which; offer `--exclude` if they are build output, or ask for the unbundled source.
5. **Report.** End state first. Then each FAIL (contradictions first, quoting the policy sentence), the NOT VERIFIED files, what was named, and the reference lists used.

## Rules

- Report the script's findings. Do not add vendors or data from reading the code by eye; if the user thinks something was missed, add it to a `--vendors` or `--fields` file and run again.
- Never edit the policy or the code. Suggested policy wording is a draft for the user and their adviser, marked as such.
- A contradiction is shown with both sides: the sentence and the code line. Whether a processor under contract counts as "sharing" is a legal question for the user's adviser, not for this check.
- An unnamed vendor stays a FAIL even if the user says "everyone uses it"; they decide whether to name it.
- Only the patterns in the reference files are looked for. A pass means none of those were missed, not that the policy is complete.

## Not for

- Terms of service, pricing, trial or refund wording → use `terms-check`.
- Reviewing a contract against a playbook → use `contract-check`.
- Secrets, keys or vulnerable dependencies in the code → use `secure`.
- Which environment variables the code reads → use `env-check`.
- Writing a privacy policy from scratch, or saying which law applies.

## Level

- beginner: explain what a third-party host or SDK is, why a policy names them, and what a contradiction means for a store review.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and RESULT lines only. Every check runs at every level.
