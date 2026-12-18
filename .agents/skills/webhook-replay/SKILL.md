---
name: webhook-replay
description: Replays signed payment events at a local webhook handler: checks it rejects bad signatures and old timestamps, applies a redelivered event once and keeps the newest state out of order. Use when someone asks "does my webhook check the signature", "what if the provider retries this event" or "test my payment webhook endpoint". Not for repeated payment API requests with an idempotency key (use idempotency-check) or a general security review of code (use secure).
license: MIT
metadata:
  pack: payments
  version: 0.7.0
  needs: python3, a webhook handler running on a local URL, its test webhook secret
---

# Webhook replay

Produces, for one running webhook handler, the answer it gave to valid, forged, unsigned, redelivered, out-of-order and stale events, and what each of them did to the handler's state file.

## Done when

- `scripts/webhook_replay.py` ran against the URL the user gave, and its RESULT line is reported as it printed it.
- Each failure names the event id, the answer code and what was expected (a 4xx for a forged or stale event, a 2xx or 409 for a redelivery, the newer status kept).
- When the handler writes a state file, it was read after the replay; without one the state checks are reported as not verified.
- The reply says the signature schemes and the tolerance are generic settings, not checked against the provider's current documentation.

End in exactly one state: **pass** (every check passed), **fail** (a forged, unsigned or stale event accepted or applied, a redelivery applied twice, an older event overwriting a newer one, a 5xx where a 2xx or 4xx was expected), **not verified** (the valid event was refused, no state file, a scheme that signs no timestamp), or **blocked** (no secret, no handler answering, a URL that is not local).

This checks the handler against generic webhook practice (rule data in `references/replay-settings.json`, checked 2026-12-10, unverified), not against a card scheme rule book or PCI DSS v4.0. It is not security or compliance advice; a qualified person signs off on a payment system.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| A running handler | the user gives its local URL, for example `http://localhost:8765/webhook` | ask the user to start it; end as blocked |
| The test webhook secret | a file (`--secret-file`) or an environment variable (`--secret-env`) | ask for the test secret, never a live one; end as blocked |
| The handler's state file | a JSON file the handler writes (format in the script's `--help`) | run without it; the state checks stay not verified |

## Steps

The script is `scripts/webhook_replay.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/webhook_replay.py"`.

1. **Check needs.** Find the handler's URL, secret file and state file in the project (a README, a `.env.example`, the handler code). If the handler is not running and it is a local script in the project, start it in the background and stop it afterwards; otherwise ask the user to start it.
2. **Pick the scheme.** Read how the handler checks the signature. `t-v1` signs `<timestamp>.<body>` in one header; `hex-body` and `base64-body` sign the body only. Name a different header with `--header` and the provider's age limit with `--tolerance`.
3. **Run the replay.**
   ```
   python3 scripts/webhook_replay.py --url <local URL> --secret-file <file> --state <state.json> [--scheme t-v1] [--header Name] [--tolerance 300] [--out .mstack/webhook-replay.json]
   ```
   Requests go only to `--url`. A non-local host is refused unless the user named a test environment and you pass `--allow-remote`.
4. **If the valid event is refused.** The result is not verified: the secret, scheme, header or event shape does not match the handler. Say which you suspect, fix the arguments and run again. Do not change the handler to make the replay pass.
5. **Report.** End state first. Then each FAIL with the event id and the code or state value, the NOT VERIFIED lines, and the run tag so the user can find the test objects in their state.

## Rules

- Report the script's lines. Do not decide from the handler's code that a check would pass.
- Never put the secret in the reply, a command line or a new file. Use the file or variable the user already has.
- A 5xx on a forged event is a failure: the provider will keep retrying it.
- Accepting a forged event and then ignoring it still fails the response check; the state check says whether it did harm.
- Never edit the user's handler or state file. Fixes are theirs; describe what failed.
- A scheme without a signed timestamp cannot stop a replayed old event: report that as not verified, not as a pass.

## Not for

- Repeated payment API calls with the same idempotency key → use `idempotency-check`.
- Card numbers or CVVs in code, logs or data → use `card-data-scan`.
- Matching captured payments to settlement reports → use `settlement-reconcile`.
- A general security review of a code change → use `secure`.
- Checking an API against its OpenAPI contract → use `api-check`.

## Level

- beginner: explain what an HMAC signature proves, why providers redeliver events and why their order is not guaranteed.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
