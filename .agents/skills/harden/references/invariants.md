# Finding invariants

An invariant is a statement about the program that is always true, or the program is wrong. Code is full of them; most are never written down, so a change breaks one without anyone noticing.

## Where they hide

- Guards and early returns: `if (!user) return` says something upstream may hand you no user. Is that allowed, and does every caller cope?
- Asserts, `!` non-null assertions, `as` casts, `unwrap()`: each is a claim the type system could not make. Find the input that breaks it.
- Comments that say must, never, always, only, assumes: a rule the author knew and the code does not enforce.
- Collections: kept sorted, unique, non-empty, bounded in size.
- Money and counts: totals equal the sum of lines; balances never go negative; a refund never exceeds the charge; counts shown equal the rows listed.
- State machines: a status only moves forward, an order cannot be both cancelled and fulfilled, every state has a way out.
- Identity and time: ids unique across retries; timestamps in one zone; `updated_at >= created_at`.
- Retries and jobs: running twice equals running once (idempotency); a crash halfway leaves a state the next run can finish.
- Boundaries: what the API accepts versus what the database stores versus what the UI can display.
- Round trips: parse then print, encode then decode, export then import gives back the original.

## Writing one down

Make it falsifiable and local: "`applyDiscount` never returns a total below zero (`src/billing/discount.ts:42`)", not "discounts work". If you cannot say what input would break it, it is not specific enough yet.

## Properties

A property test states the invariant and lets a generator search for a counterexample. Use the project's library (fast-check, Hypothesis, proptest, QuickCheck, jqwik) or the language's built-in fuzzing.

- Generate the awkward values on purpose: empty, one, the maximum, negative, zero, NaN, unicode, duplicates, unsorted, leap days, daylight-saving changes.
- Assert the rule, not a recomputation of the implementation.
- Shrink failures to the smallest input and keep that input as a named example test.
- Fix the seed in CI, print it on failure, and run more cases locally than in CI.

## Proven, inferred or broken

Record each invariant with one label and its evidence: **proven** (a check ran that could have failed: the type, test, constraint or assertion and how you saw it fail on a broken input), **inferred** (reasoned from the code only), or **broken** (a counterexample input, the observed result and the expected one). An unproven invariant is still worth listing; it tells the next change what to protect.
