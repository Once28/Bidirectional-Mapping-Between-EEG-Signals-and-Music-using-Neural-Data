---
name: feed-check
description: Checks a product feed (CSV or XML) for Google Merchant, Meta or a marketplace against required fields, value formats and length limits. Use when someone asks "will Google reject my product feed", "why are items disapproved in Merchant Center", "check my Facebook catalog feed", or before a feed upload; it lists bad prices, availability, GTINs and image URLs per item. Not for the store's own catalog gaps or duplicate SKUs (use catalog-check) or whether links load (use link-check).
license: MIT
metadata:
  pack: commerce
  version: 0.7.0
  needs: python3
---

# Feed check

Produces, for one product feed and one channel, every item with a missing required field, a malformed price, availability, condition, GTIN or URL, a duplicate id, or a value over the channel's length limit.

## Done when

- `scripts/feed_check.py` ran on the whole feed with one named channel or rules file, and its RESULT line is reported as printed.
- Each failure is named with its item id, row or item number, the field and the rule it broke.
- Currency codes the script could not judge are listed as not verified, not counted as fine.
- The reply says which rule set was used, its checked date, and that its values are an unverified subset of the channel's specification.

End in exactly one state: **pass** (every item meets the rules checked), **fail** (a missing required field, a bad format, a duplicate id, a value over a limit), **not verified** (name the items and values that could not be checked), or **blocked** (no feed, unreadable file, no items, no channel named, a bad rules file or column mapping).

The rule sets in `references/channels.json` are small subsets written on 2026-12-10 and not re-read in the channels' own documentation (`verified: false`). Channels change their rules; a pass here does not promise the channel will accept the feed.

## Needs

| Need | Check | If missing |
|---|---|---|
| python3 | `python3 --version` | end as blocked |
| The feed | a .csv, .tsv, .txt or .xml file (RSS `<item>` or Atom `<entry>`) | ask for the exported feed file; end as blocked |
| The channel | google, meta or marketplace, or the user's own rules file | ask which channel the feed goes to; end as blocked |

A feed URL is not fetched: download the file first. A spreadsheet (.xlsx) is not read: export it to CSV.

## Steps

The script is `scripts/feed_check.py` in this skill's folder. In Claude Code that is `"${CLAUDE_SKILL_DIR}/scripts/feed_check.py"`.

1. **Check needs.** Find the feed file and the channel. Read the first lines only; do not open every item by hand.
2. **Run the check.**
   ```
   python3 scripts/feed_check.py <feed.csv | feed.tsv | feed.xml> --channel google|meta|marketplace [--currency USD]
   ```
   - `--currency` fails any price not in that currency (a feed for one country is usually in one currency).
   - `marketplace` is a made-up example set. For a real marketplace, copy one channel from `references/channels.json` into a new file, put in that marketplace's rules, and pass `--rules that-file.json`.
3. **If a required column is reported missing** but the feed has it under another name, map it, for example `--map image_link="Image URL"`, and run again. Say which mapping was used.
4. **Report.** End state first. Then each FAIL grouped by rule with item ids, the NOT VERIFIED items, the warnings (recommended fields left empty), the rule set's name and checked date, and what was not checked: links and images loading, and rules outside the subset.

## Rules

- Report the script's findings. Do not judge a field by eye or rewrite a value in the reply as if it were fixed.
- Never edit the feed. Corrections belong in the store or the feed tool that produced it.
- Do not present the rule set as the channel's full or current specification; quote its checked date.
- An unknown currency code stays not verified until the user confirms it and adds it to the list.
- Availability and condition values differ by channel (`in_stock` for Google, `in stock` for Meta): check against the channel the feed is for, not the one it was exported for.

## Not for

- Missing titles, prices or stock in the store's own catalog, duplicate SKUs or broken variants → use `catalog-check`.
- Cart, discount and tax totals on orders → use `price-tax-check`.
- Whether product links and images load → use `link-check`.
- Schema.org product markup on pages → use `structured-data-check`.
- Generic CSV rules (not null, unique, ranges) on any file → use `data-check`.

## Level

- beginner: explain what a GTIN check digit is, why a channel disapproves an item, and how to map a column.
- standard: as written.
- expert: the FAIL and NOT VERIFIED lines and the RESULT line. Every check runs at every level.
