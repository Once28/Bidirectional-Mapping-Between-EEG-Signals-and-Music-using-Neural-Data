#!/usr/bin/env python3
"""Check an audit trail export for who, when, what and why, order, gaps, edits outside the trail and generic
user IDs. Read-only.

  audit_trail_check.py trail.csv                          one row per audit entry (CSV or a .json list)
  audit_trail_check.py trail.csv --records current.csv    also compare with the records' current values
  audit_trail_check.py trail.csv --max-gap-hours 24 --allow-user svc_lims_sync
  audit_trail_check.py trail.csv --map user="Changed By" --map reason="Comment"

What it checks, per entry:
  who        a user is named, and it is not a generic or shared ID (references/audit-trail-rules.json,
             --allow-user names a real service account that may stay)
  when       a timestamp is present and readable (ISO 8601, or --time-format); one without a time zone is a warning
  what       a record id; for a change, the field and an old or new value; a delete keeps the old value;
             an entry whose old and new value are the same is a warning
  why        a reason on each action listed in reason_required_for (modify and delete by default)
  order      entries sorted by the sequence column (or file order) have timestamps that never go backwards;
             sequence numbers have no gaps and no duplicates (a gap means entries are missing)
  time gaps  consecutive entries further apart than --max-gap-hours fail; without it, gaps over the
             reference value are listed as warnings
  outside    per record and field, each change's old value equals the value the trail last set; a mismatch
             means a change happened that the trail does not show
  records    with --records (columns record_id, field, value, optional last_modified): each current value
             equals the value the trail last set, and no record was modified after its last trail entry

The rule set is a reading of 21 CFR Part 11 (11.10(e)) and EU GMP Annex 11 (2011, section 9); the values in
the reference file are not verified against the current text. This is a data check, not a validation or a
compliance opinion. Not regulatory or legal advice; a qualified person (QA) signs off.

Columns are found by common names; --map canonical=header (repeatable) names a column the script missed.
Canonical names: seq timestamp user record_id field action old_value new_value reason.
Actions are read as create, modify, delete or other (login, view, sign); without an action column an entry
with no old value is a create and one with an old value is a modify.

Exit codes: 0 = pass, 1 = fail (a missing who, when, what or why, a generic user, entries out of order,
            a sequence gap, a change outside the trail, a current value the trail does not explain),
            2 = not verified (a column the check needs is not in the export, an unreadable timestamp,
                a record with no trail entry) or blocked (no file, no entries, columns it cannot map).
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
RULES_FILE = HERE.parent / "references" / "audit-trail-rules.json"

ALIASES = {
    "seq": ["seq", "sequence", "seq_no", "sequence_number", "entry_id", "audit_id", "event_id", "entry_no", "id"],
    "timestamp": ["timestamp", "date_time", "datetime", "event_time", "changed_at", "modified_at", "time", "date"],
    "user": ["user", "user_id", "username", "user_name", "changed_by", "modified_by", "performed_by", "login"],
    "record_id": ["record_id", "record", "object_id", "sample_id", "entity_id", "batch_id", "item_id"],
    "field": ["field", "field_name", "attribute", "column", "parameter", "property"],
    "action": ["action", "event", "event_type", "operation", "change_type", "activity"],
    "old_value": ["old_value", "old", "previous_value", "prior_value", "from_value", "before", "value_before"],
    "new_value": ["new_value", "new", "to_value", "after", "value_after", "value"],
    "reason": ["reason", "reason_for_change", "change_reason", "justification", "comment", "comments"],
}
REC_ALIASES = {
    "record_id": ALIASES["record_id"],
    "field": ALIASES["field"],
    "value": ["value", "current_value", "current"],
    "last_modified": ["last_modified", "modified_at", "updated_at", "last_changed"],
}
ACTIONS = {
    "create": ["create", "created", "insert", "inserted", "add", "added", "new", "entry"],
    "modify": ["modify", "modified", "update", "updated", "edit", "edited", "change", "changed", "correct", "correction"],
    "delete": ["delete", "deleted", "remove", "removed", "void", "voided"],
}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def map_headers(headers, mapping, aliases):
    found = {}
    normed = {norm(h): h for h in headers}
    for canon, actual in mapping.items():
        if actual in headers:
            found[canon] = actual
        elif norm(actual) in normed:
            found[canon] = normed[norm(actual)]
    for canon, names in aliases.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    return found


def load_rows(path):
    """Return (headers, rows as dicts) from a CSV or a JSON list."""
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("entries") or data.get("audit_trail") or data.get("records") or []
        rows = [{k: "" if v is None else str(v) for k, v in item.items()} for item in data if isinstance(item, dict)]
        headers = []
        for r in rows:
            headers += [k for k in r if k not in headers]
        return headers, rows
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader)


def parse_time(text, fmt):
    """Return (datetime in UTC or naive, has_zone); None if empty; ValueError if unreadable."""
    s = (text or "").strip()
    if not s:
        return None
    if fmt:
        t = datetime.datetime.strptime(s, fmt)
    else:
        s2 = s.replace("Z", "+00:00").replace("z", "+00:00")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s2):
            raise ValueError(f"{s} (a date without a time)")
        try:
            t = datetime.datetime.fromisoformat(s2)
        except ValueError:
            raise ValueError(s)
    if t.tzinfo is not None:
        return t.astimezone(datetime.timezone.utc).replace(tzinfo=None), True
    return t, False


def action_of(raw, old, new):
    a = norm(raw or "")
    for canon, words in ACTIONS.items():
        if a in words:
            return canon
    if raw is None:
        return "create" if not old else "modify"
    return "other" if a else ("create" if not old else "modify")


def same_value(a, b):
    """Equal as text, or as numbers when both read as numbers (7.0 and 7.00 are the same value)."""
    if a == b:
        return True
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def load_rules():
    try:
        data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"cannot read {RULES_FILE.name}: {exc}"
    return data, None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("trail", type=pathlib.Path, help="audit trail export, .csv or .json")
    ap.add_argument("--records", type=pathlib.Path, help="current values: record_id, field, value[, last_modified]")
    ap.add_argument("--max-gap-hours", type=float, help="fail when consecutive entries are further apart than this")
    ap.add_argument("--allow-user", action="append", default=[], help="a named service account that is not generic")
    ap.add_argument("--time-format", help="strptime format when timestamps are not ISO 8601")
    ap.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column")
    args = ap.parse_args()

    rules, err = load_rules()
    if err:
        print(f"blocked: {err}")
        return 2
    generic = {norm(x) for x in rules["generic_user_ids"]["value"]}
    reason_for = set(rules["reason_required_for"]["value"])
    warn_gap = float(rules["max_gap_hours_warning"]["value"])
    print(f"rule set: {rules['rule_set']['value']}")
    for key in ("rule_set", "generic_user_ids", "reason_required_for", "max_gap_hours_warning"):
        if not rules[key].get("verified"):
            print(f"note: {key} in {RULES_FILE.name} is not verified against the primary source (checked {rules[key].get('checked')})")

    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        canon, header = m.split("=", 1)
        if canon.strip() not in ALIASES:
            print(f"blocked: --map {canon!r} is not a canonical name; use one of: {' '.join(ALIASES)}")
            return 2
        mapping[canon.strip()] = header.strip()

    if not args.trail.is_file():
        print(f"blocked: {args.trail} does not exist or is not a file")
        return 2
    try:
        headers, rows = load_rows(args.trail)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"blocked: cannot read {args.trail}: {exc}")
        return 2
    if not rows:
        print(f"blocked: no entries in {args.trail}")
        return 2
    cols = map_headers(headers, mapping, ALIASES)
    need = [c for c in ("timestamp", "user", "record_id") if c not in cols]
    if need:
        print(f"columns seen: {', '.join(headers)}")
        print("name them with --map, for example " + " ".join(f'--map {c}="<header>"' for c in need))
        print(f"blocked: cannot find the {', '.join(need)} column(s)")
        return 2
    print("columns used: " + ", ".join(f"{c}={cols[c]}" for c in ALIASES if c in cols))

    fails, unverified, warns = [], [], []
    for c, what in (("old_value", "old values"), ("new_value", "new values"), ("reason", "reasons for change"),
                    ("field", "field names")):
        if c not in cols:
            unverified.append(f"the export has no {c} column, so {what} are not checked (name it with --map {c}=...)")

    def get(row, c):
        return (row.get(cols[c]) or "").strip() if c in cols else None

    entries = []
    for i, row in enumerate(rows, 2):
        old, new = get(row, "old_value"), get(row, "new_value")
        e = {"row": i, "seq": get(row, "seq"), "user": get(row, "user"), "rec": get(row, "record_id"),
             "field": get(row, "field"), "old": old, "new": new, "reason": get(row, "reason"),
             "action": action_of(get(row, "action"), old, new), "time": None}
        e["tag"] = f"row {i}" + (f" (seq {e['seq']})" if e["seq"] else "")
        try:
            parsed = parse_time(get(row, "timestamp"), args.time_format)
        except ValueError as exc:
            unverified.append(f"row {i}: unreadable timestamp {exc}")
            parsed = "?"
        if parsed is None:
            fails.append(f"row {i}: no timestamp (when)")
        elif parsed != "?":
            e["time"], zoned = parsed
            e["zoned"] = zoned
        entries.append(e)

    # who / what / why
    allowed = {norm(u) for u in args.allow_user}
    generic_rows = {}
    for e in entries:
        r = e["row"]
        if not e["user"]:
            fails.append(f"{e['tag']}: no user (who)")
        elif norm(e["user"]) in generic and norm(e["user"]) not in allowed:
            generic_rows.setdefault(e["user"], []).append(r)
        if not e["rec"]:
            fails.append(f"{e['tag']}: no record id (what)")
        if e["action"] in ("modify", "delete") and "field" in cols and not e["field"]:
            fails.append(f"{e['tag']}: {e['action']} with no field name (what)")
        if e["action"] == "delete" and "old_value" in cols and not e["old"]:
            fails.append(f"{e['tag']}: delete without the old value (what)")
        if e["action"] == "modify" and "old_value" in cols and "new_value" in cols:
            if not e["old"] and not e["new"]:
                fails.append(f"{e['tag']}: modify with no old and no new value (what)")
            elif same_value(e["old"], e["new"]):
                warns.append(f"{e['tag']}: old and new value are the same ({e['old']!r})")
        if e["action"] == "create" and "new_value" in cols and not e["new"]:
            warns.append(f"{e['tag']}: create with no value")
        if e["action"] in reason_for and "reason" in cols and not e["reason"]:
            fails.append(f"{e['tag']}: {e['action']} of {e['rec']}{'.' + e['field'] if e['field'] else ''} has no reason (why)")
    for user, rws in generic_rows.items():
        fails.append(f"user {user!r} is a generic or shared ID (row {', '.join(map(str, rws))}); "
                     "each person needs their own account (--allow-user for a named service account)")
    zoneless = [e["row"] for e in entries if e["time"] and not e.get("zoned")]
    if zoneless and len(zoneless) != len([e for e in entries if e["time"]]):
        warns.append(f"timestamps mix time zones and none: rows {', '.join(map(str, zoneless[:10]))} have no zone")
    elif zoneless:
        warns.append("timestamps carry no time zone; order is checked as written")

    # order and sequence
    if "seq" in cols:
        nums, bad_seq = [], []
        for e in entries:
            try:
                e["n"] = int(e["seq"])
                nums.append(e["n"])
            except (TypeError, ValueError):
                bad_seq.append(e["row"])
                e["n"] = None
        if bad_seq:
            unverified.append(f"sequence not a whole number on rows {', '.join(map(str, bad_seq))}")
        seen, dups = set(), set()
        for n in nums:
            (dups if n in seen else seen).add(n)
        for n in sorted(dups):
            fails.append(f"sequence number {n} is used more than once")
        if nums:
            missing = sorted(set(range(min(nums), max(nums) + 1)) - seen)
            ranges, start = [], None
            for k, n in enumerate(missing):
                if start is None:
                    start = n
                if k + 1 == len(missing) or missing[k + 1] != n + 1:
                    ranges.append(str(start) if start == n else f"{start} to {n}")
                    start = None
            if ranges:
                fails.append(f"sequence gap: entry {', '.join(ranges)} missing between {min(nums)} and {max(nums)}")
        ordered = sorted([e for e in entries if e["n"] is not None], key=lambda e: e["n"])
        order_name = "sequence order"
    else:
        ordered = list(entries)
        order_name = "file order"
        warns.append("no sequence column: deleted entries cannot be detected, order is checked in file order")
    timed = [e for e in ordered if e["time"]]
    for a, b in zip(timed, timed[1:]):
        if b["time"] < a["time"]:
            fails.append(f"out of order: {b['tag']} at {b['time']} is earlier than {a['tag']} at {a['time']} in {order_name}")
        else:
            hours = (b["time"] - a["time"]).total_seconds() / 3600
            if args.max_gap_hours is not None and hours > args.max_gap_hours:
                fails.append(f"time gap of {hours:.1f} h between {a['tag']} and {b['tag']} (limit {args.max_gap_hours:g} h)")
            elif args.max_gap_hours is None and hours > warn_gap:
                warns.append(f"time gap of {hours:.1f} h between {a['tag']} and {b['tag']} (over {warn_gap:g} h)")

    # changes outside the trail: chain of values per record and field
    last = {}
    if "old_value" in cols and "new_value" in cols:
        for e in ordered:
            if e["action"] == "other" or not e["rec"]:
                continue
            key = (e["rec"], e["field"] or "")
            if key in last and e["action"] in ("modify", "delete"):
                prev = last[key]
                if not same_value(e["old"], prev["value"]):
                    fails.append(f"outside the trail: {e['rec']}.{e['field']} was {prev['value']!r} after {prev['tag']}, "
                                 f"but {e['tag']} changes it from {e['old']!r}")
            last[key] = {"value": "" if e["action"] == "delete" else e["new"], "tag": e["tag"], "time": e["time"]}

    # current records
    rec_checked = 0
    if args.records:
        if not args.records.is_file():
            print(f"blocked: --records {args.records} does not exist")
            return 2
        try:
            rh, rrows = load_rows(args.records)
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            print(f"blocked: cannot read {args.records}: {exc}")
            return 2
        rc = map_headers(rh, {}, REC_ALIASES)
        missing = [c for c in ("record_id", "field", "value") if c not in rc]
        if missing:
            print(f"records columns seen: {', '.join(rh)}")
            print(f"blocked: the records file needs columns record_id, field and value; missing {', '.join(missing)}")
            return 2
        if "old_value" not in cols or "new_value" not in cols:
            unverified.append("current records not compared: the trail has no old and new values")
        else:
            last_by_rec = {}
            for (rec, _f), v in last.items():
                if v["time"] and (rec not in last_by_rec or v["time"] > last_by_rec[rec]):
                    last_by_rec[rec] = v["time"]
            for i, row in enumerate(rrows, 2):
                rec = (row.get(rc["record_id"]) or "").strip()
                fld = (row.get(rc["field"]) or "").strip()
                val = (row.get(rc["value"]) or "").strip()
                rec_checked += 1
                if (rec, fld) not in last:
                    unverified.append(f"records row {i}: {rec}.{fld} has no entry in the trail, so its history is not checked")
                    continue
                t = last[(rec, fld)]
                if not same_value(val, t["value"]):
                    fails.append(f"outside the trail: {rec}.{fld} is {val!r} now, but the trail last set it to "
                                 f"{t['value']!r} at {t['tag']}")
                if "last_modified" in rc:
                    try:
                        lm = parse_time(row.get(rc["last_modified"]), args.time_format)
                    except ValueError as exc:
                        unverified.append(f"records row {i}: unreadable last_modified {exc}")
                        lm = None
                    if lm and rec in last_by_rec and lm[0] > last_by_rec[rec]:
                        fails.append(f"outside the trail: {rec} was modified at {lm[0]}, after its last trail entry "
                                     f"({last_by_rec[rec]})")

    users = {e["user"] for e in entries if e["user"]}
    recs = {e["rec"] for e in entries if e["rec"]}
    print(f"checked {len(entries)} entries on {len(recs)} records by {len(users)} users, in {order_name}")
    if args.records:
        print(f"compared {rec_checked} current values from {args.records.name} with the trail")
    else:
        print("note: no --records file, so current values were not compared; only changes the trail itself contradicts were found")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    print("note: a data check against the reference rules; not a validation or compliance opinion; QA signs off")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; the trail is not a pass")
        return 2
    print(f"RESULT pass: {len(entries)} entries carry who, when, what and why, in order, with no gaps or outside changes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
