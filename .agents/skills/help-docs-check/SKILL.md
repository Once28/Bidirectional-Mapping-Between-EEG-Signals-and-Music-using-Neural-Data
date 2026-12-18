---
name: help-docs-check
description: Checks help articles (Markdown or HTML) against the product. Use when someone asks "are our help docs still right", "do the support articles match the app", or before publishing a help centre. Finds internal links and anchors that do not resolve, missing screenshots, bold button, menu and setting names absent from a UI strings file or the source, and articles written for an older version. Not for crawling a live site for dead links (use link-check) or interface wording (use ui-copy).
license: MIT
metadata:
  pack: support
  version: 0.7.0
  needs: python3
---

# Help docs check

Produces, for a folder of help articles, every internal link or anchor that leads nowhere, every screenshot that is missing or empty, every named button, menu or setting the product does not have, and every article written for a product version older than the one stated.

## Done when

- `scripts/help_docs_check.py` ran on the articles the user named, and its RESULT line is reported as it printed it.
- Each failure is named with its article, line and the missing target, image or name.
- UI names were checked against a strings file or a source folder, or the reply says they were not verified and why.
- With a stated product version, articles that state none are listed as not verified, not counted as current.

End in exactly one state: **pass** (links, screenshots, names and versions check out), **fail** (a broken link or anchor, a missing or empty screenshot, a name not found, an article older than the stated version), **not verified** (no strings or source to match names against, an article with no stated version), or **blocked** (no articles found, a strings file or folder that cannot be read, a version that cannot be parsed).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The articles | a folder or file of .md, .markdown, .html or .htm | ask where the help articles live; end as blocked |
| UI names | a strings file (.json, .properties, .strings, .po, Android .xml, .csv, .txt) or the app's source folder | without one the names are not verified; ask for it |
| Current version | the oldest product version an article may describe, from the user | without it the version check does not run; say so |

## Steps

The script is `scripts/help_docs_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/help_docs_check.py"`.

1. **Check needs.** Find the articles folder and a strings file (look for `locales/`, `i18n/`, `en.json`, `Localizable.strings`, `strings.xml`) or the source folder. Ask the user which product version is current if they want old articles flagged.
2. **Run the check.**
   ```
   python3 scripts/help_docs_check.py <docs folder | article> [--strings ui.json ...] [--source src/ ...] [--min-version 3.0] [--root site-root/]
   ```
   - `--strings` and `--source` both repeat; a name passes if any of them has it.
   - `--root` sets where links that start with `/` resolve; the default is the docs folder.
   - Bold call-outs (Note, Tip, Warning) are skipped by `references/defaults.json`; bold runs longer than six words are counted as emphasis. `--max-words` changes that.
3. **Read the output.** FAIL lines carry `article:line`. INFO lines list web links that were not fetched.
4. **Report.** End state first. Then each FAIL grouped by article, the NOT VERIFIED items, and the count of web links left unchecked.

## Rules

- Report the script's findings. Do not mark a name as present because it sounds like something the app has.
- Never edit the articles or the strings file. Suggested fixes go in the reply; the user applies them.
- A name close to a real one ("Export CSV" against "Export to CSV") is still a failure: the article says the wrong thing. Mention the near match if you see one.
- A name found in the strings or source proves the label exists somewhere, not that it is on the screen the article describes. Say so when the user asks whether a step is right.
- Web links are not fetched here. Point to `link-check` for those.

## Not for

- Broken links across a live website → use `link-check`.
- Whether interface labels are clear or consistent → use `ui-copy`.
- Proofreading article prose → use `copyedit`.
- Saved support replies with placeholders or off-policy promises → use `reply-check`.
- Sorting tickets or grouping feedback → use `ticket-triage` or `feedback-themes`.

## Level

- beginner: explain what an anchor is, why a renamed button breaks an article, and how to find the app's strings file.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
