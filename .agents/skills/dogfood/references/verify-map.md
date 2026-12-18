# Verify map

The second agent to test a product should not rediscover how to start it, sign in and reach the screen that matters. After a dogfood run, write what you learned where the next run finds it: a `## Verify` section in AGENTS.md, a `docs/VERIFY.md`, or a project skill at `.agents/skills/verify/SKILL.md` when the procedure is long. Ask before adding a new file to someone's repo; updating an existing one in the same PR is fine. The idea of a project-local verification skill comes from pstack's create-verification-skill ([cursor/plugins](https://github.com/cursor/plugins/tree/main/pstack), MIT).

## What goes in it

```
## Start
<one command from a cold checkout>, ready when <url or log line>. Seed: <command>. Reset: <command>.

## Accounts
<role>: how to get a test session (never a real password in the file; name the env var or the script).

## Journeys
| Journey | Start | Steps (selectors or labels) | Expected | Last passed |
| Checkout, card | /pricing | Choose "Annual" > Pay > test card 4242 | Receipt shows annual price; order_created fires once | 2026-12-06 at abc1234 |

## Traps
Things that look broken but are not (a slow first build, a feature flag), and things that are broken but look fine.
```

## Keep it true

- Every journey row is something you ran, with the commit it last passed on. A row you could not run says so.
- Keep it short enough to read before every run. Delete journeys for features that are gone.
- Secrets, real customer data and personal accounts never go in it.
