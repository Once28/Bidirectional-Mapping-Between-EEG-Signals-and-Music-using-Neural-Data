---
name: course-a11y-check
description: Checks course pages (HTML, Markdown) and video folders for missing alt text, videos with no captions or transcript, skipped headings, vague link text and tables with no header row. Use when a teacher asks "is my course accessible", "do all my lecture videos have captions", "check alt text in the module" or before a course goes live in the LMS. Not for a rendered page with axe and keyboard (use a11y-audit) or writing subtitle files (use captions).
license: MIT
metadata:
  pack: edu
  version: 0.7.0
  needs: python3
---

# Course accessibility check

Produces, for a course folder or one page, every image with no usable alt text, every video with no caption or transcript file, every skipped or empty heading, every vague or empty link and every table with no header row, each with its file and line.

## Done when

- `scripts/course_a11y_check.py` ran on the folder or page the user named, and its RESULT line is reported as it printed it.
- Each FAIL is reported with its file, line and rule (alt, captions, headings, links, tables).
- Videos on other hosts (YouTube, Vimeo), linked videos that are not on disk and document types the script does not read (.pdf, .docx, .pptx) are listed as not verified, not counted as fine.
- The reply says which rule set the checks map to (WCAG 2.2, five criteria, by pattern) and that this is not a full audit.

End in exactly one state: **pass** (all five checks found nothing), **fail** (at least one image, video, heading, link or table failed), **not verified** (name the items that could not be checked and why), or **blocked** (no path, no .html, .md or video files, or a rules file that cannot be read).

The checks map to WCAG 2.2 criteria 1.1.1, 1.2.1, 1.2.2, 1.3.1, 2.4.4 and 2.4.6 as listed in `references/a11y-rules.json` (not re-read in the W3C text; `verified: false`). Passing them does not show conformance with Section 508, the ADA or EN 301 549. It is not legal advice; the institution's accessibility officer or a qualified reviewer signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The course material | a folder or file path with .html, .htm, .md or video files | ask for an export of the course (most LMSs export a folder or a zip to unpack); end as blocked |

## Steps

The script is `scripts/course_a11y_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/course_a11y_check.py"`.

1. **Check needs.** Find the course folder or page. If it is a zip, ask the user to unpack it; do not unpack it over their files.
2. **Run the check.**
   ```
   python3 scripts/course_a11y_check.py <course folder | page.html | unit.md> [--json-out .mstack/course-a11y.json] [--rules my-rules.json]
   ```
   - Captions count when a file with the video's name sits beside it (`lecture1.vtt`, `lecture1.en.srt`), or a transcript whose name contains "transcript" (`lecture1-transcript.txt`), or either in a `captions/` or `transcripts/` folder next to it.
   - `--rules` takes the user's own phrase lists in the shape of `references/a11y-rules.json`; the shipped lists are small examples.
   - `--json-out` writes a new file and refuses to overwrite one.
3. **Read the output.** FAIL lines are findings. NOT VERIFIED lines are items the script could not see. WARN lines (generic alt such as "image", no h1, a bare URL as link text, a caption file beside a `<video>` that has no `<track>`) are advice the user may ignore.
4. **Report.** End state first. Then each FAIL grouped by rule with file and line, the NOT VERIFIED items with what to check by hand, then the warnings. Close with the rule-set sentence above.

## Rules

- Report the script's findings. Do not add or drop one by reading the page yourself.
- Never edit the course files. Suggest the fix (the alt text to write, the heading level to use) and let the user make it.
- `alt=""` on an HTML image marks it decorative and passes; say so, and ask the user to confirm the image carries no information.
- A YouTube or Vimeo video stays not verified. Do not assume the host's automatic captions are there or are accurate.
- The script checks that captions exist, not that they are accurate or in sync. Say this when captions pass.

## Not for

- A rendered web page with axe-core and a keyboard walk → use `a11y-audit`.
- Writing or timing subtitle files for a video → use `captions`.
- Broken links across a live site → use `link-check`.
- Rubric levels and points → use `rubric-check`; gradebook maths → use `gradebook-check`.

## Level

- beginner: explain why each rule matters to a student using a screen reader or watching with the sound off, and show one example fix per rule.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
