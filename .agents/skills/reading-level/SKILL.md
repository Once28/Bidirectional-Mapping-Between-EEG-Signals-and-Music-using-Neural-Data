---
name: reading-level
description: Scores public-facing text in Markdown, HTML or .txt for Flesch-Kincaid grade and Flesch reading ease, per document and per paragraph, against a target grade the user sets. Use when someone asks "is this page plain English", "what reading age is this notice", "get this letter down to grade 8" or wants long sentences, passive voice and jargon flagged before text goes public. Lists each long sentence and each word from an editable jargon list. Not for proofreading or grammar (use copyedit) or interface microcopy (use ui-copy).
license: MIT
metadata:
  pack: public
  version: 0.7.0
  needs: python3
---

# Reading level

Produces, for each page or document, its Flesch-Kincaid grade and Flesch reading ease, the paragraphs that score well above the target, every sentence over the word limit, every jargon word from the list, and sentences that may be passive.

## Done when

- `scripts/reading_level.py` ran on every file the user named with the target grade the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its file, line and the paragraph or sentence it is about.
- Files too short to score, unreadable, or of a type the script does not read are listed as not verified, not counted as fine.
- The reply says which jargon list and which limits were used, and that the defaults are unverified mstack starting points.

End in exactly one state: **pass** (document grade at or under the target, no paragraph over target plus margin, no long sentence, no listed jargon), **fail** (any of those, or ease below `--min-ease`), **not verified** (name the files and why), or **blocked** (no target grade, no readable files, or a jargon or thresholds file that cannot be read).

A grade is an estimate from word and sentence length. It does not prove the text is clear, and a pass is not a finding that the text meets the US Plain Writing Act of 2010, a state readability law, or any other plain-language rule. The script checks only the target and limits the user gives. It is not legal advice; where a law or contract sets a readability standard, a qualified person signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The text | .md, .markdown, .html, .htm or .txt files, or a folder of them | ask for the file or an export; end as blocked |
| A target grade | the user states one (for example 8) | ask for it; do not pick one; end as blocked until given |
| A jargon list | optional: the user's own .json or .txt | the example set in `references/jargon.json` is used, and the reply says so |

Word, PDF and Pages files are not read; they show as not verified. Ask for an export to .txt, .md or .html.

## Steps

The script is `scripts/reading_level.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/reading_level.py"`.

1. **Check needs.** Find the files. If the user has not given a target grade, ask for one before running.
2. **Run the check.**
   ```
   python3 scripts/reading_level.py <file or folder> --target-grade 8 [--jargon words.json] [--min-ease 60] [--report reading.json]
   ```
   - `--max-sentence-words`, `--paragraph-margin`, `--min-paragraph-words` and `--min-document-words` override the defaults in `references/thresholds.json`.
   - A .txt jargon list has one `term = plainer word` per line. `--no-jargon` skips that check.
   - `--report` writes JSON to a new file and refuses to overwrite one.
3. **If blocked.** Say what the script printed after `blocked:` and what is needed.
4. **Report.** End state first. Then each document's grade and ease, each FAIL line with file and line, the NOT VERIFIED items, then the passive-voice warnings as suggestions.

## Rules

- Report the script's numbers. Do not estimate a grade by eye or round it into a pass.
- Never rewrite the user's file. If the user asks for plainer wording, suggest it in the reply or in a new file, then run the check again on that.
- A paragraph can fail while the whole document passes; report both.
- Passive voice is found by a rule of thumb and only warns. Some hits are adjectives ("is closed").
- Scores are for English. For other languages say the grade is not verified rather than reporting it.
- Do not lower the target grade or raise a limit to make a check pass unless the user asks.

## Not for

- Spelling, grammar or house style → use `copyedit`.
- Button labels, error messages and other interface words → use `ui-copy`.
- Whether a page works with a screen reader or keyboard → use `a11y-audit`.
- Whether an accessibility conformance report covers every criterion → use `acr-check`.
- Translating a page → use `translate-check`.

## Level

- beginner: explain what a grade level means (US school years), why short paragraphs are not scored, and how jargon differs from technical terms the reader needs.
- standard: as written.
- expert: the document scores, FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
