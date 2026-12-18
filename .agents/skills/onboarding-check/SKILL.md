---
name: onboarding-check
description: Checks a new hire's onboarding checklist against a role template and lists items missing for the role, no owner or due date, day-one items due late, and overdue ones. Use when someone asks "is everything ready for the new starter on Monday", "check this onboarding list", "are the laptop and accounts sorted before day one", or before a first day. Not for offer letters (use offer-check), interview kits (use interview-kit-check) or rules on any CSV (use data-check).
license: MIT
metadata:
  pack: people
  version: 0.7.0
  needs: python3
---

# Onboarding check

Produces, for one new hire, the template items missing from their checklist, every item with no owner or no due date, day-one items due after the start date, overdue items and day-one items still open once the hire has started.

## Done when

- `scripts/onboarding_check.py` ran on the hire's checklist with a role template, and its RESULT line is reported as it printed it.
- Each failure is named with the item, its category, its owner where there is one, and the date it was judged on.
- Items the script could not judge (a status word it does not know, an unreadable date) are listed as not verified, not counted as ready.
- The reply names the template and its version, and says it is the only rule set checked.

End in exactly one state: **pass** (every template item is on the checklist, owned, dated within its deadline, and nothing is overdue), **fail** (an item missing for the role, no owner, no due date, due after its deadline, overdue, or a day-one item not done after the start date), **not verified** (name the items and why), or **blocked** (no checklist, no start date, a role the template does not have, or columns the script cannot map).

The rule set is the user's own role template (the script prints its `version`). It does not check employment law, right-to-work deadlines (such as US Form I-9 timing) or what a contract has to contain. It is not legal or HR advice; HR or a qualified person signs off before day one.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The checklist | a .csv with one row per item, or a .json with a `hire` block and `items` | ask for an export from the HR or IT tracker; end as blocked |
| A role template | the user's template JSON, or `references/role-template.json` as an example | without the user's own, say the result is against the made-up example only |
| Role and start date | in the checklist, or given by the user | ask; end as blocked |

A spreadsheet (.xlsx) is not read directly: export the sheet to CSV first.

## Steps

The script is `scripts/onboarding_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/onboarding_check.py"`.

1. **Check needs.** Find the checklist and a template. Read the checklist's header row and the template's role names; do not judge the items by eye.
2. **Run the check.**
   ```
   python3 scripts/onboarding_check.py <checklist.csv | .json> --template <template.json> --role <role> --start YYYY-MM-DD [--as-of YYYY-MM-DD]
   ```
   - `--as-of` is the day the check is judged on; it defaults to today. Pass the date the user names.
   - `references/role-template.json` shows the template format: `by_day 1` means due on or before the start date, `by_day 5` means by the fifth calendar day. Its roles and items are made up.
   - `references/statuses.json` lists the status words read as done or open. A word not there is not verified.
3. **If blocked on columns.** The script prints the columns it saw. Map them, for example `--map item="Task" --map owner="Assigned to"`, and run again. Say which mapping was used.
4. **If blocked on the role.** The script lists the roles in the template. Ask which one fits; do not pick one.
5. **Report.** End state first. Then each FAIL with item, owner and date, the NOT VERIFIED items, warnings (items done after their deadline, category or duplicate notes), and checklist items that are not in the template.

## Rules

- Report the script's findings. Do not mark an item done or fill in an owner in the reply.
- Never edit the checklist or the template. Changes are made by the owners in their own tracker.
- An item missing for the role is a finding even if the user says it is not needed for this hire: say so, and let them change the template.
- An unknown status stays not verified. Do not guess that "with IT" means done.
- Personal details in the checklist (names, emails) are not repeated beyond what the finding needs.

## Not for

- Checking an offer letter's salary, equity and dates → use `offer-check`.
- Interview questions mapped to skills → use `interview-kit-check`.
- Pay range and wording in a job post → use `job-post-check`.
- Plain rules on any CSV (not null, unique) → use `data-check`.
- Writing a new onboarding plan or welcome email.

## Level

- beginner: explain what by_day means and why day-one items (accounts, laptop, contract) block a first day.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
