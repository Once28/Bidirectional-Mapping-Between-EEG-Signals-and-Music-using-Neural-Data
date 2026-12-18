---
name: idempotency-check
description: Checks that payment endpoints give the same answer for a repeated idempotency key, from a saved HAR or JSON log or by replaying requests against a local test server. Use when asking "can a retry double charge", "are my payment endpoints idempotent" or "did one order get charged twice". Lists duplicate charges, changed answers and reused keys the server accepted with a different body. Not for webhook signatures or duplicate events (use webhook-replay) or matching payments to payouts (use settlement-reconcile).
license: MIT
metadata:
  pack: payments
  version: 0.7.0
  needs: python3; for replay, a payment server the user runs locally with test keys
---

# Idempotency check

Produces, per idempotency key, whether repeated requests got the same answer: duplicate charges, changed answers, a reused key accepted with a different body, and payment requests sent with no key.

## Done when

- `scripts/idempotency_check.py` ran on the log or replay file the user gave, and its RESULT line is reported as printed.
- Each FAIL is named with its key, the request numbers and the two charge ids or the fields that changed.
- Keys whose answers are missing from the log, or requests that timed out, are listed as not verified.
- The reply says what was not checked: two requests with one key at the same moment, and key expiry.

End in exactly one state: **pass** (every key sent more than once got the same answer, and changed bodies were refused), **fail** (a duplicate charge, a different answer, a changed body accepted, or a missing key with `--require-key`), **not verified** (no key was sent twice, an answer was not saved, a request timed out), or **blocked** (no file, a format the script cannot read, the server not reachable, a host that is not local).

This checks behaviour against mstack's own rules and the header and status conventions in `references/idempotency.json` (based on the IETF Idempotency-Key header draft, checked 2026-12-10, unverified). It is not a PCI DSS or card-network assessment and not legal or compliance advice; a qualified person signs off on payment controls.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| A log, or a requests file | a HAR saved from dev tools or a proxy with content, a JSON or JSON-lines log, or a list of requests to replay | ask for one; end as blocked |
| For replay: a local test server | the user names its URL, e.g. `http://localhost:4242` | ask the user to start it; end as blocked |

## Steps

The script is `scripts/idempotency_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/idempotency_check.py"`.

1. **Check needs.** Find the log or requests file. Look at one record to see which header or field carries the key; do not read the whole log by hand.
2. **Check a saved log.**
   ```
   python3 scripts/idempotency_check.py log <capture.har | log.json | log.jsonl> [--require-key]
   ```
   - A key header other than `Idempotency-Key`: add `--key-header X-Request-Key`.
   - A response field that changes on every answer (a trace id): add `--ignore trace` and say so in the report.
   - `--id-field` and `--amount-field` name the charge id and amount fields if they are not `id` and `amount`.
3. **Or replay against a local test server.** Only when the user gives the URL and confirms it is their test server with test keys: replay creates real records there.
   ```
   python3 scripts/idempotency_check.py replay <requests.json> --url http://localhost:4242
   ```
   Each request is sent twice with one fresh key, then once with a changed body (`changed_body`, or the amount plus 1). Hosts other than localhost, 127.0.0.1, `*.localhost` or `*.test` are refused unless the user names one with `--allow-host`. Never point it at a live payment provider.
4. **Keep a record if asked.** `--out .mstack/idempotency-report.json` writes the findings to a new file; it refuses to overwrite.
5. **Report.** End state first. Then each FAIL with key, request numbers and ids or fields, then the NOT VERIFIED items, then warnings (retries after a 409, 429 or 5xx, payment POSTs with no key), then what was not checked.

## Rules

- Report the script's findings. Do not decide by eye that two answers are "the same".
- A duplicate charge is a failure even when the amounts match: two ids for one key is two charges.
- A first answer of 409, 429 or 5xx followed by a different answer is a warning, not a failure.
- A log with no key sent twice proves nothing: it is not verified, not a pass.
- Never send replay traffic to a host the user did not give, and never to a live provider.
- Never edit the log or the requests file.

## Not for

- Webhook signatures, duplicate or out-of-order events → use `webhook-replay`.
- Card numbers or CVVs in code, logs or data → use `card-data-scan`.
- Matching captured payments to settlement reports and payouts → use `settlement-reconcile`.
- Comparing an API with its OpenAPI contract → use `api-check`.
- Grouping errors in a plain server log → use `log-triage`.

## Level

- beginner: explain what an idempotency key is (one key per intended charge, so a retry returns the first answer) and why a changed body must be refused.
- standard: as written.
- expert: the FAIL, NOT VERIFIED and RESULT lines only. Every check runs at every level.
