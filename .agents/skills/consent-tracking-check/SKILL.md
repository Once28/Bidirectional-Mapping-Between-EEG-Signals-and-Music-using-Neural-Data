---
name: consent-tracking-check
description: Lists requests to tracking hosts that a HAR capture shows before the consent signal, and checks the recorded consent state against what fired after accept or reject. Use when someone asks if analytics or ad pixels fire before the cookie banner is answered, or if clicking reject really stops tracking. Not legal advice. Not for checking that expected analytics events arrive with the right properties (use tracking-check) or UTM tags on campaign links (use utm-check).
license: MIT
metadata:
  pack: adtech
  version: 0.7.0
  needs: python3, a HAR export from browser dev tools
---

# Consent tracking check

Produces, for one recorded page load, every request to a listed tracking host made before the consent signal or after a reject, every tracking cookie sent or set too early, and whether the consent state recorded (the banner's cookie or request, Google consent mode `gcs`) matches the button that was clicked.

## Done when

- `scripts/consent_check.py` ran on each capture the user gave, with `--choice` set to the button clicked in it, and its RESULT line is reported as printed.
- Each FAIL is named with its time offset, host and path, and its rule (before consent, after reject, cookie, recorded state, consent mode).
- Requests the script could not place before or after the click, and signals whose state it could not read, are listed as not verified, not counted as fine.
- The reply names the tracker list used and says it is an example list unless the user supplied their own.

End in exactly one state: **pass** (no listed tracker before consent or after reject, and the recorded state and consent mode match the click), **fail** (any of those, with the lines), **not verified** (no consent signal found, a state that cannot be read, requests that cannot be placed in time), or **blocked** (no capture, not a HAR, or the user has not said which button was clicked).

Rule set: the prior-consent expectation of the EU ePrivacy Directive 2002/58/EC art. 5(3) as amended by 2009/136/EC, with GDPR consent terms, as summarised in `references/rule-set.json` (from memory, marked not verified). The script reports what the capture sent and when; it does not decide what is lawful in any country. This is not legal advice; a qualified person (privacy counsel or the DPO) signs off.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| A HAR of one page load | a `.har` file with `log.entries` | ask for one: fresh private window, dev tools Network tab with "Preserve log", load the page, click the banner button, export HAR; end as blocked |
| Which button was clicked | accept, reject, or none (banner left alone) | ask; the script ends blocked without it |

One capture covers one choice. To check both, ask for two captures, each in a fresh private window, and run the script once per capture.

## Steps

The script is `scripts/consent_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/consent_check.py"`.

1. **Check needs.** Find the HAR and confirm which button was clicked in it. Do not read the HAR by hand; it can be many megabytes.
2. **Run the check.**
   ```
   python3 scripts/consent_check.py capture.har --choice accept|reject|none [--hosts my-hosts.json] [--signal cookie:NAME]
   ```
   - The tracker list is `references/tracking-hosts.json`: a small example set with a category per host (analytics and advertising fail, tag-manager warns). The user's own list goes in with `--hosts`.
   - The consent signal is looked up in `references/consent-signals.json`. If the site's banner writes another cookie or calls another endpoint, pass `--signal cookie:NAME` or `--signal url:REGEX`, or `--signal-time` with the click time.
   - `--allow-denied-pings` turns `gcs=G100` requests into warnings. Use it only when the user says they decided such pings are acceptable, and say so in the report.
   - `--out findings.json` writes the findings to a new file; it refuses to overwrite.
3. **If not verified on the signal.** Show the printed line, ask which cookie or request the banner writes (or the click time), and run again with `--signal` or `--signal-time`.
4. **Read the unlisted hosts line.** Third-party hosts not on the list are printed but not judged. Name them and ask whether any is a tracker; if so, add it to the user's own list and run again.
5. **Report.** End state first. Then each FAIL line, the NOT VERIFIED lines, the warnings, the unlisted hosts, the tracker list used, and the not-legal-advice line.

## Rules

- Report the script's lines. Do not judge a request as fine because the vendor calls it cookieless or anonymous; that is the user's decision, recorded with `--allow-denied-pings` or their own list.
- A capture made in a profile with an earlier choice stored is not evidence; a tracking cookie sent before consent says so.
- Never edit the HAR or the site's code. Fixes are the user's to make.
- A HAR can hold cookies and tokens. Quote hosts and paths, not cookie values beyond the consent state.
- Per-category choices (analytics yes, ads no) are checked only through consent mode `gcs`; say so when the user made one.

## Not for

- Whether sign_up or purchase events arrive with the right name and properties → use `tracking-check`.
- UTM tags on campaign links → use `utm-check`.
- Ad spend against invoices and budget → use `ad-spend-reconcile`.
- Writing a privacy policy or cookie notice, or deciding what the law requires.

## Level

- beginner: explain what a HAR is, how to record one in a fresh private window, and what "before the consent signal" means on a timeline.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
