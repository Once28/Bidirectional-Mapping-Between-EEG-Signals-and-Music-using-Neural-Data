---
name: modern-web-check
description: Scans HTML, CSS and JavaScript source for outdated web patterns with file, line and the current platform way, split into to fix (unsafe innerHTML, zoom blocked, string eval) and to modernize (div dialogs, tooltip libraries, keyCode, moment). Use when the user asks "is this frontend code outdated", wants legacy patterns found or a web codebase modernized, or plans a frontend refactor. Not for a rendered accessibility audit (use a11y-audit), a security review of a change (use secure) or live load speed (use page-speed).
license: MIT
metadata:
  pack: web
  version: 0.7.0
  needs: python3
---

# Modern web check

Lists older web patterns in the user's source files, each with the current platform way and when keeping the old one is right, from a script's scan.

## Done when

- `scripts/modern_web.py` ran on the folder or files the user named and printed its `RESULT` line.
- Every "to fix" finding is in the reply with file, line, problem and the replacement.
- Each "to modernize" rule is named once with its count and files; findings are not repeated one by one unless there are few.
- Any change made to the code was followed by a second run of the script, and its new `RESULT` line is quoted.
- The reply says the scan reads source text only: it does not run the page, so a rendered check (a11y-audit, design-review) is still needed for behaviour.

End in exactly one state: **pass**, **fail**, **not verified** (no web source files found, or some files could not be read), or **blocked** (path missing, or the user must decide what to keep).

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The code | the user named a folder, or the current project has web source files | ask which folder; do not scan the whole disk |

## Steps

The script is `scripts/modern_web.py` in this skill's folder (`"${CLAUDE_SKILL_DIR}/scripts/modern_web.py"` in Claude Code).

1. **Check needs.**
2. **Scan the folder the user named** (the app's source, not the whole repo if it holds other projects).
   ```
   python3 scripts/modern_web.py src
   python3 scripts/modern_web.py . --exclude legacy/ --json .mstack/modern-web.json
   python3 scripts/modern_web.py src --only fix
   python3 scripts/modern_web.py --list-rules
   ```
   node_modules, build output, dot folders and `.min` files are skipped. `--strict` makes "to modernize" findings fail too.
3. **Read each finding against its "keep when" line.** Open the file at that line before calling it real. A finding is a false positive when the value is a constant, a fallback for older browsers, vendored code, or the match is in a comment or string. Say which ones you dropped and why.
4. **Only when the user asked to change the code:** fix "to fix" items first, then modernize one rule at a time, keeping existing fallbacks where the "keep when" line says so. To keep a finding on purpose, add a note on its line or the line above: `// mstack-keep: <rule-id> <reason>`. A note without a reason does not count.
5. **Run the script again** after any change and quote the new `RESULT` line.
6. **Report.** End state first. Then the "to fix" findings, then "to modernize" by rule with counts, then what was kept on purpose, then dropped false positives and anything not checked.

## Rules

- The rules live in `references/rules.json`, dated. Browser support for newer features (anchor positioning, the Sanitizer API, Temporal, scroll-driven animations) changes; before replacing a library, check current support for the browsers the project targets and say what you checked.
- "To fix" items are measurable problems and block. "To modernize" items are advice the user may decline.
- Never remove a working fallback just to make the scan pass. Keep it and add a keep note with the reason.
- Do not add a polyfill or a new dependency without asking.
- The scan reads files only. It makes no network calls and runs none of the project's code.

## Not for

- Accessibility failures on a rendered page → use `a11y-audit`.
- Security problems in a change (secrets, dependencies, entry points) → use `secure`.
- How fast a live page loads → use `page-speed`.
- Whether a built page looks right at each width → use `design-review`.

## Level

- beginner: explain each rule in one sentence, show one before and after example for the first fix, and ask before changing more than one file.
- standard: as written.
- expert: the "to fix" lines, per-rule counts and the end state only. Every rule still runs.
