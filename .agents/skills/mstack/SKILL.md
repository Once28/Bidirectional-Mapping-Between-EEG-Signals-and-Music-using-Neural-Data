---
name: mstack
description: "Finds which mstack skill or pack fits a task from a map of 223 agent skills in 45 packs, each of which runs a Python check on the user's own files and ends in pass, fail, not verified or blocked. Use when the user asks \"is there a skill for this?\", \"which mstack skill checks X?\", \"what can mstack do?\" or wants the list of packs. Not for doing the task itself: this names a skill and where to get it; it never runs one."
license: MIT
metadata:
  version: "0.7.0"
---

# mstack finder

Names the one mstack skill that fits a task, with the reason and the pack that holds it, or says that none fits.

## Done when

- The reply names at most one skill, why it fits, what it needs, its test results and the pack that holds it.
- Or it says that no mstack skill fits, which is a complete answer.
- Nothing was run.

## Steps

1. Read `references/skills.json` in this skill's folder. Each entry has the skill name, its pack, its description, what it needs and its measured tests. `packs` lists every pack with its status: "experimental" means some skills are untested or the field is regulated and its rule files are unverified.
2. Match the user's own words against the descriptions, including each "Not for" line. Pick at most one skill. If two fit, choose the closer "Use when" and mention the other in one clause.
3. Answer in this shape: the skill, one sentence on why, what it needs, its tests (say "not tested" plainly), the pack name, and that the pack is installed from the mstack marketplace as the README describes: https://github.com/manjunani/mstack#install
4. Stop. The full packs carry the scripts that give each verdict; this finder only points to them.

## Rules

- Never claim a skill ran or passed. This plugin holds no scripts.
- "No skill fits" is a good answer. Do not stretch a skill over a task it was not written for.
- Name at most three skills in any reply.
- Pack status "experimental" is said out loud when the named skill's pack has it.
