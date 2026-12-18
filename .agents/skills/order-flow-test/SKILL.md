---
name: order-flow-test
description: Runs a test checkout on a local or staging store, cart to confirmation to refund, checking every status, amount and the final order state. Use when asked "does checkout still work", "place a test order and refund it", "test the order flow on staging", or after cart, payment or refund code changed. Not for cart and tax maths in exported orders (use price-tax-check), a live production store, or matching an API to its OpenAPI spec (use api-check).
license: MIT
metadata:
  pack: commerce
  version: 0.7.0
  needs: python3, a running local or staging store the user names, a flow file of its API calls
---

# Order flow test

Places test orders on the store the user names through a scripted sequence of HTTP calls (cart, items, checkout, confirmation, refund) and reports every response and final order field that does not match what the flow expects.

## Done when

- `scripts/order_flow_test.py` ran the user's flow against the base URL the user gave, and its RESULT line is reported as it printed it.
- Each failure is named with its step, the field and the expected and actual value (status, amount, sum or order status).
- The flow has a refund call and a call marked `"final": true` that reads the order after the refund; if either is missing the run is not verified, not a pass.
- Steps that were skipped or got no answer are listed as not verified.

End in exactly one state: **pass** (every call answered as expected and the final order state matched), **fail** (a status, value, amount or sum that does not match, or a response that is not JSON), **not verified** (no final-state call, no refund call, skipped calls, a dry run), or **blocked** (no flow file, a host that is not a local or staging store, a card number that is not a known test card, a missing environment variable, the store not running).

The orders are test orders on a test store. The script refuses hosts that do not look like a test store and card numbers that are not published test cards. Payment card rules (PCI DSS) are out of scope.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| A running test store | the base URL the user gave; the first call answers | ask the user to start it; end as blocked |
| A flow file | JSON with the calls in order; `--help` shows the format | write one with the user from their store's API, then confirm it |
| Auth, if the store needs it | an environment variable the user sets | ask the user to set it; never paste a token into the flow or the chat |

## Steps

The script is `scripts/order_flow_test.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/order_flow_test.py"`.

1. **Check needs.** Get the base URL from the user. Find or write the flow file. `references/flow-example.json` is a complete example for a made-up store; adapt its paths and fields to the user's API, keep its refund and final-state calls.
2. **Dry run first** when the flow is new: it prints each call and its checks and sends nothing.
   ```
   python3 scripts/order_flow_test.py flow.json --base-url http://localhost:8000 --dry-run
   ```
3. **Run it.**
   ```
   python3 scripts/order_flow_test.py flow.json --base-url <url> [--header "Authorization: Bearer {{env:STORE_TOKEN}}"] [--out .mstack/order-flow-<date>.json]
   ```
   - A staging host passes when one label of its name, not the top-level domain, is staging, dev, test, qa, sandbox or preview (`references/safety.json`); `myshop.dev` is blocked. Redirects are not followed. Any other host is blocked. Add `--allow-host <host>` only after the user confirms in this conversation that it is a test store.
   - `--out` writes a new evidence file and refuses to overwrite one.
4. **If blocked.** Say what the script printed: start the store, set the variable, use a test card, or confirm the host.
5. **Report.** End state first. Then each FAIL line with step, field, actual and expected, the NOT VERIFIED lines, and what the final order state showed.

## Rules

- Expected values in the flow come from the store's stated prices, rates and rules or from the user, not from the store's own answer.
- Report the script's lines. Do not re-run calls by hand with curl and call the result a pass.
- Never point the script at a live store, and never put a real card number, password or token in a flow file.
- Each run creates orders on the store. Say so, and say the store's own test data clean-up is the user's.
- A 5xx or a dropped connection is a finding; do not retry until it passes.

## Not for

- Cart, discount, shipping, tax and rounding maths on exported orders → use `price-tax-check`.
- Product data (titles, prices, stock, variants) → use `catalog-check`.
- Merchant or marketplace feed fields → use `feed-check`.
- Whether an API matches its OpenAPI contract → use `api-check`.
- Whether a deploy is live and answering → use `deploy-check`.
- Retried payment calls charging twice (idempotency) → out of scope; this skill sends each call once.

## Level

- beginner: explain what each call in the flow does and why the refund and final-state calls matter.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
