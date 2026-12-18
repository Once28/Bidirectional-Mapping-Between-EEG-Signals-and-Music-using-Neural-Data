---
name: harden
description: "Turn bugs the repo already fixed into tests that fail without the fix, find the invariants the code relies on, and prove each one or produce a counterexample. Use for \"harden this\", \"make sure this never breaks again\", \"turn every fixed bug into a test\", \"find the invariants\", before a risky rewrite, or after a run of regressions."
---

# Harden

A codebase keeps a record of how it breaks: every fix commit is a bug that happened once. Most of them were fixed without a test, so nothing stops them coming back. This skill reads that record, turns the fixes that matter into tests that fail on the old code, then writes down the rules the code assumes and checks each one empirically.

`<skill-dir>` means this skill's folder. Run its scripts from the project root.

Ask for the ambitious version and measure toward it: "every bug we have fixed is now a test", "every implicit invariant is proven or has a counterexample". Report how far you got with numbers, not adjectives.

When a correctness or test request is vague (solid, safe, fair, never breaks), open [the vocabulary](references/vocabulary.md) and use the systems or production term. Do not load it by default.

## 1. Read the fix history

```sh
node <skill-dir>/scripts/fix-history.mjs                 # last two years, candidates first
node <skill-dir>/scripts/fix-history.mjs --path src/billing --since "1 year ago" --json
```

It lists fix commits, the source files each touched, whether a test changed in the same commit, and the files fixed more than once. A subject is a lead, not a fact: open the diff (`git show <sha>`) before you trust it. Add the issue tracker's closed bugs and incident notes when you can read them.

Rank the candidates: files fixed more than once, money, auth, data loss and migrations first; cosmetic fixes last. Pick a batch you can finish. A shallow clone hides history: `git fetch --unshallow` first, or say the count is partial.

## 2. Turn each fix into a test that can fail

For each chosen fix:

1. Name the bug in one sentence: the input, what happened, what should have happened.
2. Write the test at the level the bug escaped from. A user-facing bug gets an end-to-end or integration test; a parsing or arithmetic bug gets a unit or [property test](references/invariants.md#properties).
3. **Prove it can fail.** Run it against the code before the fix and watch it fail for the right reason, then run it on the current code and watch it pass. The quickest way is a scratch worktree: `git worktree add ../harden-pre <sha>^`, apply only the test there, run it, then remove the worktree. A test that passes on the broken code guards nothing: rewrite it or drop it and say so.
4. Where one instance stands for a class (an off-by-one at a boundary, a timezone, an empty list), state the class as a property so generated inputs find the neighbours too.

Keep each test with the code it covers and name it after the behaviour, not the ticket. One commit per bug, so a reviewer can check each test against its fix.

## 3. Find the invariants

Read the code for rules it assumes but never states: [finding invariants](references/invariants.md) lists where they hide (asserts, guards, comments that say "must" or "never", database constraints, sorted or unique collections, money that must balance, state machines, idempotent retries). Write each one as a sentence that could be false, with its `file:line`.

Then settle each one, cheapest first:

| Settle with | When |
| --- | --- |
| The type system | The rule is about shape: make the illegal state unrepresentable. |
| A property test | The rule holds for all inputs: generate them and attack it. |
| A database or schema constraint | The rule is about stored data. |
| A runtime assertion | The rule can only be checked live; fail loudly at the boundary. |
| A counterexample | You found an input that breaks it. That is a bug: report it with the input and the file:line before fixing. |

"Proven" means a check ran and could have failed. Reading the code and agreeing is inferred, not proven: label it so.

## 4. Verify the hardening

Run the full suite twice to catch new flakes. Property tests need a fixed seed in CI and a printed seed on failure. For a rewrite that follows, the tests written here become the differential baseline (see [verification](references/verification.md)).

## Finish

- **Numbers**: fixes read, candidates chosen, tests added that failed on the old code, invariants listed, proven, counterexamples found.
- **Each test**: the bug it guards, the commit it reproduces, and the before/after result you saw.
- **Counterexamples**: the input, the broken rule, `file:line`, fixed or left for a decision.
- **Not done**: candidates skipped and why (no way to reproduce, external service, needs data you do not have).

Every claim carries how you know: measured (a run you saw), inferred (read from code) or not verified.

## Rules

- Never weaken an existing test or check to make room for a new one.
- A test that cannot fail is deleted, not committed.
- Do not change behaviour while hardening. A counterexample that needs a behaviour change is a separate, named fix.
