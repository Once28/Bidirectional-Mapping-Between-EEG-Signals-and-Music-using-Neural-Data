# Task shapes

The loop is the same for every task; the proof is not. Name the shape before planning, because it decides what has to exist before the first line of the fix. Adapted from the playbooks in Lauren Tan's [pstack](https://github.com/cursor/plugins/tree/main/pstack) (MIT), paraphrased and cut to what changes astack's proof.

Ask for the ambitious version of the goal and measure toward it. "Make it faster" becomes a number and a target; "clean this up" becomes "half the code, every test still green". Report where you stopped and what the next step would buy.

Be empirical: every claim in the plan, the PR and the reply is **measured** (a run you saw), **inferred** (read from code or docs) or **not verified**. Say which.

| Shape | Before changing code | Done means |
| --- | --- | --- |
| **Bug fix** | Reproduce it: a failing test, or a recorded repro (command, input, observed versus expected). Find the cause, not the line that shows the symptom. | The test fails on the old code and passes on the new one; the original repro passes; neighbours of the bug (same class, other inputs) are checked. |
| **Feature** | Name the data shape first: what is stored, what is derived, what crosses each boundary. Then the thinnest path a user can touch. | The acceptance table in the plan, every row proven. |
| **Performance** | A baseline number with its method (tool, input size, warm or cold, how many runs, spread). One hypothesis per change. | Before and after under the same method; keep only measured wins, one commit each; report the spread, not the best run. A change that does not move the number is reverted. |
| **Refactor** | Characterisation tests that pin today's behaviour, including the odd parts. No behaviour change rides along. | Same tests green before and after, no test edited to pass; behaviour changes go in their own PR. |
| **Investigation** | Read-only. | An answer with `file:line` evidence, what was ruled out, and the confidence of each claim. |
| **Rewrite or migration** | A differential harness: old and new on the same inputs. | Differences are zero or each one is listed as intended. |

## Hillclimbing a metric

For sustained "make this better" work against one number (bundle size, p95 latency, test time, error rate):

1. Fix the method and record the baseline.
2. Write the next hypothesis and the change you expect from it.
3. Make the one change, measure the same way, and keep it only if it beats the spread.
4. Commit each accepted win on its own with its before and after in the message.
5. Stop at the target, when three hypotheses in a row fail, or when the next win costs more than it buys. Say which.
