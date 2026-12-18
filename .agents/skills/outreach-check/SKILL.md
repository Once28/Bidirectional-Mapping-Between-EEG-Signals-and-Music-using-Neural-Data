---
name: outreach-check
description: Checks sales email drafts and sequences before sending: placeholders like {{first_name}} left in, blank merge values per recipient, no subject, unsubscribe line or sender address, links that hide another domain, sends per day over a limit. Use when asked "is this email ready to send", "check my outreach sequence", "will any merge fields come out blank", or before loading a campaign into a sending tool. Not for social posts (use post-check), SPF or DMARC (use mail-domain-check) or lead lists (use lead-list-check).
license: MIT
metadata:
  pack: sales
  version: 0.7.0
  needs: python3
---

# Outreach check

Produces, for each draft email or sequence step, the problems that would embarrass or break a send: placeholders left in, recipients with blank merge values, no subject, no way to unsubscribe, no postal address, misleading links, and days over the sending limit.

It reads files only. It never sends an email and makes no network call.

## Done when

- `scripts/outreach_check.py` ran on every draft or sequence the user gave, and the reply quotes its FAIL and WARN lines and its RESULT line.
- When the drafts have placeholders and a recipient list exists, the check ran with `--merge`, so empty values are named by line.
- When the user named a sending limit, sends per day were counted against it.

End in exactly one state: **pass** (no failures; warnings listed), **fail** (a placeholder left in, an empty merge value, no subject, no unsubscribe, no postal address, a misleading link, a day over the limit), **not verified** (a draft could not be read, or a limit was given with nothing to count; say which), or **blocked** (no drafts found, an unreadable merge, footer or schedule file).

This checks the text of the emails. It is not legal advice on email or privacy law (CAN-SPAM, GDPR, PECR and others); a qualified person decides what the law in each market asks for.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The drafts | .md, .txt, .html or .eml files, a folder of them, or a sequence CSV (step, day, subject, body) | ask for them; end as blocked |
| Recipient list, if the drafts have placeholders | a CSV with one column per placeholder | without it every placeholder fails as unfilled; ask for it |

## Steps

The script is `scripts/outreach_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/outreach_check.py"`.

1. **Check needs.** Find the drafts, and ask whether a recipient list and a daily sending limit exist.
2. **Run it.**
   ```
   python3 scripts/outreach_check.py <draft | folder | sequence.csv> [--merge recipients.csv] [--footer footer.md] [--address "12 Example Road, Pune 411001"] [--daily-limit 50 --start 2026-12-14 | --schedule sends.csv]
   ```
   - `--footer`: the text the sending tool adds to every email (unsubscribe line, address). Use it instead of failing a draft for something the tool adds; say in the reply that the footer was assumed.
   - Merge tags the sending tool fills itself (`{{unsubscribe_url}}`, `*|UNSUB|*`) are listed in `references/esp-tags.json` and are not treated as unfilled.
   - `--daily-limit` with a sequence CSV and `--merge` counts recipients per step on each date; with `--schedule` it counts the planned sends per date.
3. **Report.** End state first. Then each FAIL by email, the recipients with empty values (by merge file line), the days over the limit, then warnings (long subject, http links, spam-trigger phrases) and the link domains found.

## Rules

- Quote the script's findings. Do not rewrite the email unless the user asks; when asked, write a new file and run the check again on it.
- An empty merge value is a failure even if most recipients are fine. Name the lines; do not drop those recipients yourself.
- Link text that shows one domain and goes to another fails, even for click tracking. The user may accept it knowingly; say so in the reply.
- Spam-trigger phrases and subject length are conventions (`references/`, unverified). They warn; they never fail a send.
- Never send, schedule or upload an email.

## Not for

- Character limits and hashtags of a social post → use `post-check`.
- SPF, DKIM and DMARC records of the sending domain → use `mail-domain-check`.
- Duplicates, bad addresses and consent in the lead list → use `lead-list-check`.
- Whether the claims in the email are true → use `claim-check`.
- Grammar and wording edits → use `copyedit`.

## Level

- beginner: explain why a blank merge value or a missing unsubscribe line matters, and what a sending limit protects.
- standard: as written.
- expert: FAIL and WARN lines, days over the limit and the RESULT line. Every check runs at every level.
