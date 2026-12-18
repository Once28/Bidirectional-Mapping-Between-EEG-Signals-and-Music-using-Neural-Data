#!/usr/bin/env python3
"""Check a new hire's onboarding checklist against a role template: every item there, an owner and a due date
on each, day-one items due by the start date, and nothing overdue. Read-only.

  onboarding_check.py checklist.csv --role engineer --start 2026-12-14
  onboarding_check.py checklist.json                   role and start_date taken from its "hire" block
  onboarding_check.py checklist.csv --role sales --start 2026-12-14 --template our-template.json --as-of 2026-12-10
  onboarding_check.py checklist.csv --map item="Task" --map owner="Assigned to"

Checklist formats:
  CSV    one row per item. Columns found by common names: item category owner due_date status done_date
         (and role, start_date, which then apply to every row).
  JSON   {"hire": {"role": "engineer", "start_date": "2026-12-14"}, "items": [{"item": ..., "owner": ...}, ...]}
         or a plain list of items.
--map canonical=header (repeatable) names a column the script missed.

What it checks, per item in the role template (default: the made-up example in references/role-template.json):
  missing     the template item has no row on the checklist (matched by name, case and punctuation ignored)
  owner       the row names an owner
  due date    the row has a due date, and it is no later than start date + by_day - 1 (by_day 1 = day one)
  overdue     not done and the due date is before --as-of (default: today)
  day one     on or after the start date, every by_day 1 item is done
Rows not in the template are listed for information. Status words come from references/statuses.json;
a status it does not know is not verified, never read as done. Dates are YYYY-MM-DD unless --date-format.

The rule set is the role template you give (its "version" is printed). It does not check employment law,
right-to-work deadlines or what a contract has to contain. Not legal or HR advice; a qualified person signs off.

Exit codes: 0 = pass, 1 = fail (an item missing for the role, no owner, no due date, due after its deadline,
            overdue, a day-one item not done), 2 = not verified (an unreadable date, an unknown status)
            or blocked (no checklist, role not in the template or with no
            valid items, no start date, no item column).
            The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT_TEMPLATE = HERE.parent / "references" / "role-template.json"
STATUS_FILE = HERE.parent / "references" / "statuses.json"

ALIASES = {
    "item": ["item", "task", "name", "checklist_item", "step", "what"],
    "category": ["category", "type", "group", "kind"],
    "owner": ["owner", "assignee", "assigned_to", "responsible", "who"],
    "due_date": ["due_date", "due", "due_on", "deadline", "due_by"],
    "status": ["status", "state", "done", "complete"],
    "done_date": ["done_date", "completed_on", "completed", "done_on", "completed_date"],
    "role": ["role", "job", "position", "role_template"],
    "start_date": ["start_date", "start", "first_day", "day_one"],
}


def norm(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").strip().lower()).strip("_")


def blocked(msg):
    print(f"blocked: {msg}")
    return 2


def parse_date(text, fmt):
    s = str(text or "").strip()
    if not s:
        return None
    try:
        return datetime.datetime.strptime(s, fmt).date()
    except ValueError:
        raise ValueError(s)


def map_headers(headers, mapping):
    found, normed = {}, {norm(h): h for h in headers}
    for canon, actual in mapping.items():
        if actual in headers:
            found[canon] = actual
        elif norm(actual) in normed:
            found[canon] = normed[norm(actual)]
    for canon, names in ALIASES.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    return found


def load_checklist(path, mapping):
    """Return (rows as canonical dicts, hire dict, headers seen)."""
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        hire = {}
        if isinstance(data, dict):
            hire = {norm(k): v for k, v in (data.get("hire") or {}).items()}
            items = data.get("items") or data.get("checklist") or []
        else:
            items = data
        if not isinstance(items, list):
            raise ValueError("'items' is not a list")
        headers = sorted({k for it in items if isinstance(it, dict) for k in it})
        cols = map_headers(headers, mapping)
        rows = [{c: it.get(h) for c, h in cols.items()} for it in items if isinstance(it, dict)]
        hire_cols = map_headers(list(hire), {})
        hire = {c: hire.get(h) for c, h in hire_cols.items()}
        return rows, hire, headers, cols
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        cols = map_headers(headers, mapping)
        rows = [{c: r.get(h) for c, h in cols.items()} for r in reader]
    return rows, {}, headers, cols


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("checklist", type=pathlib.Path, help="the hire's checklist, .csv or .json")
    ap.add_argument("--template", type=pathlib.Path, default=DEFAULT_TEMPLATE,
                    help="role template JSON (default: the made-up example in references/)")
    ap.add_argument("--role", help="role name in the template (else the checklist's role)")
    ap.add_argument("--start", help="start date, YYYY-MM-DD (else the checklist's start_date)")
    ap.add_argument("--as-of", help="date to judge overdue items on (default: today)")
    ap.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of the dates (default %%Y-%%m-%%d)")
    ap.add_argument("--map", action="append", default=[], metavar="canonical=header",
                    help="name the column for a canonical field: " + " ".join(ALIASES))
    args = ap.parse_args()

    mapping = {}
    for m in args.map:
        if "=" not in m:
            return blocked(f"--map {m!r} is not canonical=header")
        k, v = m.split("=", 1)
        if k.strip() not in ALIASES:
            return blocked(f"--map {k.strip()!r} is not a canonical name; use one of: {' '.join(ALIASES)}")
        mapping[k.strip()] = v.strip()

    if not args.checklist.exists():
        return blocked(f"{args.checklist} does not exist; give the hire's checklist as .csv or .json")
    if args.checklist.is_dir():
        return blocked(f"{args.checklist} is a folder; give one checklist file")
    if not args.template.exists():
        return blocked(f"template {args.template} does not exist")
    try:
        template = json.loads(args.template.read_text(encoding="utf-8"))
        statuses = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        return blocked(f"cannot read the template or statuses file: {exc}")
    done_words = {s.lower() for s in statuses["done"]["value"]}
    open_words = {s.lower() for s in statuses["open"]["value"]}

    try:
        rows, hire, headers, cols = load_checklist(args.checklist, mapping)
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return blocked(f"cannot read {args.checklist}: {exc}")
    if "item" not in cols:
        return blocked(f"no item column; columns seen: {', '.join(headers) or 'none'}. "
                       f"Name it with --map item=<header>")
    rows = [r for r in rows if str(r.get("item") or "").strip()]
    if not rows:
        return blocked(f"no checklist items in {args.checklist}")

    role = args.role or hire.get("role") or next((r.get("role") for r in rows if r.get("role")), None)
    if not isinstance(template, dict) or not isinstance(template.get("roles"), dict):
        return blocked(f"template {args.template.name} has no 'roles' object; see references/role-template.json")
    roles = {norm(k): (k, v) for k, v in template["roles"].items()}
    if not role:
        return blocked(f"no role given; use --role with one of: {', '.join(k for k, _ in roles.values())}")
    if norm(role) not in roles:
        return blocked(f"role {role!r} is not in the template {args.template.name}; "
                       f"roles there: {', '.join(k for k, _ in roles.values())}")
    role_name, entry = roles[norm(role)]
    titems = entry["value"] if isinstance(entry, dict) and "value" in entry else entry
    if not isinstance(titems, list) or not titems:
        return blocked(f"role {role_name} in {args.template.name} lists no items; a pass needs a rule set")
    for t in titems:
        ok = isinstance(t, dict) and str(t.get("item") or "").strip()
        try:
            ok = ok and int(t.get("by_day", 1)) >= 1
        except (TypeError, ValueError):
            ok = False
        if not ok:
            return blocked(f"template item {t!r} for role {role_name} needs an 'item' name and a whole-number "
                           f"by_day of 1 or more")

    start_text = args.start or hire.get("start_date") or next((r.get("start_date") for r in rows if r.get("start_date")), None)
    if not start_text:
        return blocked("no start date; give --start YYYY-MM-DD")
    try:
        start = parse_date(start_text, args.date_format)
    except ValueError:
        return blocked(f"start date {start_text!r} is not a date in format {args.date_format}")
    try:
        as_of = parse_date(args.as_of, "%Y-%m-%d") if args.as_of else datetime.date.today()
    except ValueError:
        return blocked(f"--as-of {args.as_of!r} is not YYYY-MM-DD")

    print(f"checklist: {args.checklist} ({len(rows)} rows)")
    print(f"template: {args.template.name} version {template.get('version', 'not given')}, role {role_name}, "
          f"{len(titems)} items")
    if args.template.resolve() == DEFAULT_TEMPLATE.resolve():
        print("WARN the template is the made-up example in references/role-template.json; use your own with --template")
    print(f"start date (day one): {start}; judged as of {as_of}")

    by_name = {}
    dupes = []
    for r in rows:
        key = norm(r["item"])
        if key in by_name:
            dupes.append(str(r["item"]).strip())
        else:
            by_name[key] = r

    fails, unverified, warns, info, fine = [], [], [], [], []
    for t in titems:
        name, cat = t["item"], t.get("category", "")
        by_day = int(t.get("by_day", 1))
        deadline = start + datetime.timedelta(days=by_day - 1)
        when = "day one" if by_day == 1 else f"day {by_day}"
        row = by_name.pop(norm(name), None)
        tag = f"{name} [{cat}]"
        if row is None:
            fails.append(f"{tag}: missing for role {role_name} (due by {when}, {deadline})")
            continue
        bad, nv = [], []
        rcat = norm(row.get("category"))
        if rcat and cat and rcat != norm(cat):
            warns.append(f"{tag}: the checklist puts it under {row.get('category')!r}")
        owner = str(row.get("owner") or "").strip()
        if not owner:
            bad.append("no owner")
        status = str(row.get("status") or "").strip().lower()
        if status in done_words:
            is_done = True
        elif status in open_words:
            is_done = False
        else:
            is_done = None
            nv.append(f"status {row.get('status')!r} is not a known done or open word (references/statuses.json)")
        due = None
        try:
            due = parse_date(row.get("due_date"), args.date_format)
            if due is None:
                bad.append("no due date")
        except ValueError as exc:
            nv.append(f"unreadable due date {exc}")
        if due and due > deadline:
            bad.append(f"due {due} is after its deadline {deadline} ({when})")
        if is_done is False:
            if due and due < as_of:
                bad.append(f"overdue: not done, due {due}, as of {as_of}")
            if by_day == 1 and as_of >= start:
                bad.append(f"not done by day one ({start})")
        if is_done:
            try:
                dd = parse_date(row.get("done_date"), args.date_format)
                if dd and dd > deadline:
                    warns.append(f"{tag}: done {dd}, after its deadline {deadline}")
            except ValueError as exc:
                warns.append(f"{tag}: unreadable done date {exc}")
        for b in bad:
            fails.append(f"{tag}: {b}" + (f" (owner {owner})" if owner and b != "no owner" else ""))
        for n in nv:
            unverified.append(f"{tag}: {n}")
        if not bad and not nv:
            fine.append(f"{tag}: {'done' if is_done else 'open'}, owner {owner}, due {due}")

    for r in by_name.values():
        info.append(f"{str(r['item']).strip()}: on the checklist but not in the {role_name} template (not checked)")
    for d in dupes:
        warns.append(f"{d}: listed more than once; only the first row was checked")
    open_count = sum(1 for x in fine if ": open," in x)
    if open_count and as_of < start:
        info.append(f"{open_count} template item(s) still open and not yet due")

    print(f"checked and fine: {len(fine)} of {len(titems)} template items")
    for x in fine:
        print(f"  ok   {x}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    print(f"note: checked against role template version {template.get('version', 'not given')} only; "
          "employment-law and right-to-work rules are not checked")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; they are not a pass")
        return 2
    print(f"RESULT pass: {len(titems)} template items present, owned, dated and on time for {start}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
