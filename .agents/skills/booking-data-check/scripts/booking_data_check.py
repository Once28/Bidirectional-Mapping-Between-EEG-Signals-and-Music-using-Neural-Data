#!/usr/bin/env python3
"""Check booking data for consistency: segment order and connection times, passengers across segments,
travel after the booking date, and the same passenger booked twice on the same segment. Read-only.

  booking_data_check.py bookings.csv                  one row per passenger per segment
  booking_data_check.py bookings.json                 a list of bookings (or one booking)
  booking_data_check.py bookings/                     a folder of .json bookings
  booking_data_check.py bookings.csv --rules my-rules.json --min-connection 60
  booking_data_check.py bookings.csv --map booking_ref="PNR" --map passenger="Traveller"

What it checks, per booking (rows that share a booking reference):
  order        segments in order: by segment number when given, else by departure time
  connections  at the same airport, the next segment departs after the previous one arrives, and at least
               the minimum connection time later (references/connection-rules.json or --rules); a gap
               longer than max_connection_hours is listed as a stopover, not a connection
  durations    a segment arrives after it departs, only when times carry a UTC offset (+05:30, Z);
               local times without an offset cannot be compared across time zones
  booked       the first departure is on or after the booking date
  passengers   every passenger is on every segment, nobody is listed twice on a segment, names are spelled
               the same way, and the stated passenger count matches each segment
  duplicates   across bookings: the same passenger on the same flight and date (or the same route and
               departure time) in two booking references
Rows whose status is in cancelled_status (cancelled, void, xx ...) are left out and listed.

JSON booking: {"booking_ref": "BK1", "booking_date": "2026-11-20", "pax_count": 2,
               "passengers": ["Ada Example", "Ben Example"],
               "segments": [{"segment": 1, "flight": "EXA101", "origin": "BLR", "destination": "DEL",
                             "depart": "2026-12-01 08:00", "arrive": "2026-12-01 10:45"}]}
A segment may carry its own "passengers" list. Times are ISO (2026-12-01 08:00, 2026-12-01T08:00+05:30)
unless --datetime-format is given. Columns are found by common names; --map canonical=header names a
column the script missed. Canonical names: booking_ref booking_date pax_count passenger segment carrier
flight origin destination depart arrive status.

The thresholds are example values unless you pass your own --rules; the script says so in its output.
It does not check fares, fare rules, visas or whether a real airline publishes a given flight.

Exit codes: 0 = pass, 1 = fail (a connection out of order or too short, travel before booking, a passenger
            missing or doubled, a count that does not match, a duplicate booking),
            2 = not verified (a time it could not read, no arrival time, no booking date) or blocked
                (no bookings, columns it cannot map). The last line printed is the result.
"""
import argparse
import csv
import datetime
import difflib
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "connection-rules.json"
DEFAULT_RULES = {"min_connection_minutes": 45, "max_connection_hours": 24, "max_segment_hours": 20,
                 "by_airport": {}, "cancelled_status": ["cancelled", "canceled", "void", "voided", "refunded",
                                                        "xx", "hx", "uc"]}

ALIASES = {
    "booking_ref": ["booking_ref", "booking_reference", "pnr", "record_locator", "booking_id", "booking",
                    "confirmation", "confirmation_number", "reservation", "reservation_id", "locator"],
    "booking_date": ["booking_date", "booked_on", "booked", "date_booked", "created", "created_at", "issue_date",
                     "ticketed_on"],
    "pax_count": ["pax_count", "pax", "passengers_count", "number_of_passengers", "party_size", "travellers_count",
                  "travelers_count", "passenger_count"],
    "passenger": ["passenger", "passenger_name", "pax_name", "name", "traveller", "traveler", "traveller_name",
                  "traveler_name", "guest"],
    "segment": ["segment", "segment_no", "segment_number", "seg", "leg", "leg_no", "sequence"],
    "carrier": ["carrier", "airline", "operator", "marketing_carrier"],
    "flight": ["flight", "flight_no", "flight_number", "service", "train", "train_no"],
    "origin": ["origin", "from", "dep_airport", "departure_airport", "depart_from", "board_point", "dep"],
    "destination": ["destination", "to", "arr_airport", "arrival_airport", "arrive_at", "off_point", "arr"],
    "depart": ["depart", "departure", "departure_time", "dep_time", "departs", "departure_datetime", "std"],
    "arrive": ["arrive", "arrival", "arrival_time", "arr_time", "arrives", "arrival_datetime", "sta"],
    "status": ["status", "segment_status", "booking_status"],
}
NEEDED = ["booking_ref", "passenger", "origin", "destination", "depart"]
TITLES = {"MR", "MRS", "MS", "MISS", "MSTR", "MASTER", "DR", "PROF", "MX", "SIR", "INF", "CHD"}


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def name_key(raw):
    """Name with case, punctuation, order and titles set aside: 'SAMPLE/FINN MR' == 'Finn Sample'."""
    words = [w for w in re.split(r"[^A-Z0-9']+", raw.upper()) if w and w not in TITLES]
    return " ".join(sorted(words))


def plain(raw):
    return " ".join(raw.split()).casefold()


def map_headers(headers, mapping):
    found = {}
    normed = {norm(h): h for h in headers}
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


def read_csv(path, mapping):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        raw = list(reader)
    cols = map_headers(headers, mapping)
    rows = []
    for i, r in enumerate(raw, 2):
        row = {c: (r.get(cols[c]) or "").strip() for c in cols}
        row["_where"] = f"row {i}"
        rows.append(row)
    return rows, headers, set(cols)


def flatten(item, label, mapping):
    """One JSON booking -> rows of passenger x segment."""
    cols = map_headers(list(item.keys()), mapping)
    top = {c: ("" if item.get(cols[c]) is None else str(item.get(cols[c])).strip()) for c in cols
           if not isinstance(item.get(cols[c]), (list, dict))}
    pax = item.get("passengers") or item.get("travellers") or item.get("travelers") or []
    segs = item.get("segments") or item.get("legs") or item.get("flights") or []
    rows, seen = [], set(cols)
    for n, seg in enumerate(segs, 1):
        if not isinstance(seg, dict):
            continue
        sc = map_headers(list(seg.keys()), mapping)
        seen |= set(sc)
        base = dict(top)
        base.update({c: ("" if seg.get(sc[c]) is None else str(seg.get(sc[c])).strip()) for c in sc
                     if not isinstance(seg.get(sc[c]), (list, dict))})
        base.setdefault("segment", str(n))
        names = seg.get("passengers") or pax
        for p in names:
            p = p.get("name", "") if isinstance(p, dict) else p
            rows.append(dict(base, passenger=str(p).strip(), _where=f"{label} segment {n}"))
        if not names:
            rows.append(dict(base, passenger="", _where=f"{label} segment {n}"))
    if pax or any(isinstance(s, dict) and s.get("passengers") for s in segs):
        seen.add("passenger")
    return rows, seen


def read_json(src, mapping):
    files = sorted(src.glob("*.json")) if src.is_dir() else [src]
    rows, seen, bad, keys = [], set(), [], set()
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            bad.append(f"{f.name}: {exc}")
            continue
        items = data if isinstance(data, list) else data.get("bookings", [data]) if isinstance(data, dict) else []
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                bad.append(f"{f.name}: item {idx} is not an object")
                continue
            keys.update(item.keys())
            r, s = flatten(item, f.name + (f" item {idx}" if len(items) > 1 else ""), mapping)
            rows += r
            seen |= s
    return rows, sorted(keys), seen, bad


def load_rules(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    rules = dict(DEFAULT_RULES)
    for k in rules:
        if k in data:
            v = data[k]
            rules[k] = v.get("value") if isinstance(v, dict) and "value" in v else v
    rules["by_airport"] = {str(a).upper(): v for a, v in (rules["by_airport"] or {}).items()}
    rules["cancelled_status"] = [str(s).lower() for s in rules["cancelled_status"]]
    return rules, data


def parse_dt(text, fmt):
    """Return (datetime, date_only). Raises ValueError if unreadable."""
    s = (text or "").strip()
    if not s:
        return None, False
    if fmt:
        return datetime.datetime.strptime(s, fmt), False
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return datetime.datetime.fromisoformat(s), True
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.datetime.fromisoformat(s), False


def parse_date(text):
    s = (text or "").strip()
    if not s:
        return None
    return datetime.date.fromisoformat(s[:10])


def show(dt):
    return dt.isoformat(sep=" ", timespec="minutes")


def mins(delta):
    return int(delta.total_seconds() // 60)


def fmt_m(m):
    sign = "-" if m < 0 else ""
    m = abs(m)
    return f"{sign}{m // 60}h{m % 60:02d}" if m >= 60 else f"{sign}{m} min"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="a CSV (one row per passenger per segment), a .json file, or a folder of .json")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--rules", help="JSON thresholds in the format of references/connection-rules.json")
    p.add_argument("--min-connection", type=int, help="minimum connection in minutes (overrides the rules file)")
    p.add_argument("--datetime-format", help="strptime format of the times (default: ISO, offsets allowed)")
    args = p.parse_args()

    src = pathlib.Path(args.source)
    if not src.exists():
        print(f"blocked: {src} does not exist")
        return 2
    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = m.split("=", 1)
        if k.strip() not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(ALIASES)}")
            return 2
        mapping[k.strip()] = v.strip()
    rules_path = pathlib.Path(args.rules) if args.rules else RULES_FILE
    try:
        rules, raw_rules = load_rules(rules_path)
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        if args.rules:
            print(f"blocked: cannot read the rules file {args.rules}: {exc}")
            return 2
        rules, raw_rules = dict(DEFAULT_RULES), {}
    if args.min_connection is not None:
        rules["min_connection_minutes"] = args.min_connection
    unverified_rules = [k for k, v in raw_rules.items() if isinstance(v, dict) and v.get("verified") is False]

    read_problems = []
    try:
        if src.is_dir() or src.suffix.lower() == ".json":
            rows, headers, cols, read_problems = read_json(src, mapping)
        else:
            rows, headers, cols = read_csv(src, mapping)
    except (OSError, UnicodeDecodeError, csv.Error, ValueError) as exc:
        print(f"blocked: cannot read {src}: {exc}")
        return 2
    missing_cols = [c for c in NEEDED if c not in cols]
    if not rows:
        for r in read_problems:
            print(f"could not read: {r}")
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no bookings found in {src}")
        return 2
    if missing_cols:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no column for {', '.join(missing_cols)}; name it with --map {missing_cols[0]}=<header>")
        return 2

    fails, unverified, warns, info, fine = [], [], [], [], []
    for r in read_problems:
        unverified.append(f"could not read {r}")
    cancelled = [r for r in rows if r.get("status", "").lower() in rules["cancelled_status"]]
    for r in cancelled:
        info.append(f"{r.get('booking_ref') or '?'} {r['_where']}: status {r['status']}, left out of the checks")
    active = [r for r in rows if r not in cancelled]
    bookings, order = {}, []
    for r in active:
        ref = r.get("booking_ref", "")
        if not ref:
            unverified.append(f"{r['_where']}: no booking reference, row not checked")
            continue
        if ref not in bookings:
            bookings[ref] = []
            order.append(ref)
        bookings[ref].append(r)

    n_segs = sum(len({(r.get("segment"), r.get("origin"), r.get("depart")) for r in rs}) for rs in bookings.values())
    print(f"booking data check: {len(bookings)} bookings, {n_segs} segments, {len(rows)} rows from {src}")
    print(f"rules: {rules_path.name if args.rules else 'references/connection-rules.json'}; minimum connection "
          f"{rules['min_connection_minutes']} min"
          + (f" ({len(rules['by_airport'])} airport overrides)" if rules["by_airport"] else "")
          + f", stopover after {rules['max_connection_hours']} h, longest segment {rules['max_segment_hours']} h")
    if "booking_date" not in cols:
        unverified.append("no booking date column, so travel after the booking date is not checked")

    dup_index = {}
    flagged = set()
    naive_seen = False
    for ref in order:
        rs = bookings[ref]
        bad, nv = [], []
        # --- group rows into segments ---
        segs, seg_order = {}, []
        for r in rs:
            key = r.get("segment") or f"{r.get('origin', '')}-{r.get('destination', '')} {r.get('depart', '')}"
            if key not in segs:
                segs[key] = {"rows": [], "f": r}
                seg_order.append(key)
            s = segs[key]
            s["rows"].append(r)
            for c in ("origin", "destination", "depart", "arrive", "flight"):
                if r.get(c) and s["f"].get(c) and r[c] != s["f"][c]:
                    warns.append(f"{ref} segment {key}: rows disagree on {c} ({s['f'][c]} vs {r[c]} at "
                                 f"{r['_where']}); the first was used")
        for c in ("booking_date", "pax_count"):
            vals = {r.get(c) for r in rs if r.get(c)}
            if len(vals) > 1:
                warns.append(f"{ref}: rows disagree on {c} ({', '.join(sorted(vals))}); the first was used")
        seglist = []
        for key in seg_order:
            f = segs[key]["f"]
            s = {"key": key, "origin": f.get("origin", "").upper(), "dest": f.get("destination", "").upper(),
                 "flight": (f.get("carrier", "") + f.get("flight", "")).upper().replace(" ", ""),
                 "dep": None, "arr": None, "rows": segs[key]["rows"], "dep_text": f.get("depart", "")}
            for c, tgt in (("depart", "dep"), ("arrive", "arr")):
                try:
                    dt, date_only = parse_dt(f.get(c), args.datetime_format)
                except ValueError:
                    nv.append(f"segment {key}: unreadable {c} time {f.get(c)!r}")
                    continue
                if dt is None:
                    if c == "depart":
                        nv.append(f"segment {key}: no departure time")
                    continue
                if date_only:
                    s[c + "_date_only"] = True
                s[tgt] = dt
            if not s["origin"] or not s["dest"]:
                bad.append(f"segment {key}: missing origin or destination")
            elif s["origin"] == s["dest"]:
                bad.append(f"segment {key}: origin and destination are both {s['origin']}")
            seglist.append(s)
        numbered = all(re.fullmatch(r"\d+", str(s["key"])) for s in seglist)
        if numbered:
            seglist.sort(key=lambda s: int(s["key"]))
        else:
            seglist.sort(key=lambda s: (s["dep"] is None, s["dep"].replace(tzinfo=None) if s["dep"] else 0))
        aware = {s[k].tzinfo is not None for s in seglist for k in ("dep", "arr") if s[k]}
        mixed = len(aware) > 1
        if mixed:
            nv.append("times mix UTC offsets and local times, so durations and connections are not checked")
        elif aware == {False}:
            naive_seen = True
        # --- durations ---
        for s in seglist:
            if s["dep"] and s["arr"] and not mixed and s["dep"].tzinfo is not None:
                d = mins(s["arr"] - s["dep"])
                if d <= 0:
                    bad.append(f"segment {s['key']} {s['origin']}-{s['dest']}: arrives {show(s['arr'])} before or at its "
                               f"departure {show(s['dep'])}")
                elif d > rules["max_segment_hours"] * 60:
                    warns.append(f"{ref} segment {s['key']}: {fmt_m(d)} in the air, longer than "
                                 f"{rules['max_segment_hours']} h; check the times")
        # --- connections ---
        for a, b in zip(seglist, seglist[1:]):
            if mixed:
                break
            label = f"segment {a['key']} -> {b['key']}"
            if a["dest"] != b["origin"] and aware != {True}:
                warns.append(f"{ref} {label}: arrives {a['dest']}, next departs {b['origin']}; different airports, "
                             f"so the gap is not timed")
                continue
            if b["dep"] is None:
                continue
            if a["arr"] is None:
                nv.append(f"{label}: no arrival time for segment {a['key']}, connection at {a['dest']} not checked")
                continue
            if a.get("arrive_date_only") or b.get("depart_date_only"):
                nv.append(f"{label}: times are dates only, connection at {a['dest']} not checked")
                continue
            gap = mins(b["dep"] - a["arr"])
            need = rules["by_airport"].get(a["dest"], rules["min_connection_minutes"])
            where = a["dest"] if a["dest"] == b["origin"] else f"{a['dest']}/{b['origin']}"
            if gap < 0:
                bad.append(f"{label}: segment {b['key']} departs {where} {show(b['dep'])}, {fmt_m(-gap)} before segment "
                           f"{a['key']} arrives {show(a['arr'])}; segments out of time order")
            elif gap < need:
                bad.append(f"{label}: {fmt_m(gap)} to connect at {where}, below the {need} min minimum")
            elif gap > rules["max_connection_hours"] * 60:
                info.append(f"{ref} {label}: {fmt_m(gap)} at {where}, a stopover or return, not a connection")
            else:
                fine.append(f"{ref} {label}: {fmt_m(gap)} at {where}")
        # --- travel after booking ---
        bd_text = next((r.get("booking_date") for r in rs if r.get("booking_date")), "")
        if "booking_date" in cols:
            first = next((s for s in seglist if s["dep"]), None)
            try:
                bd = parse_date(bd_text)
            except ValueError:
                bd = None
                nv.append(f"unreadable booking date {bd_text!r}")
            if bd is None and bd_text == "":
                nv.append("no booking date, travel after booking not checked")
            elif bd and first:
                if first["dep"].date() < bd:
                    bad.append(f"travel on {first['dep'].date()} (segment {first['key']}) is before the booking date "
                               f"{bd}")
        # --- passengers ---
        on = {}
        spellings = {}
        for s in seglist:
            counted = {}
            for r in s["rows"]:
                raw = r.get("passenger", "")
                if not raw:
                    bad.append(f"segment {s['key']}: {r['_where']} has no passenger name")
                    continue
                k = name_key(raw)
                counted.setdefault(k, []).append(raw)
                spellings.setdefault(k, {}).setdefault(plain(raw), (raw, s["key"]))
            for k, raws in counted.items():
                if len(raws) > 1:
                    bad.append(f"segment {s['key']}: {raws[0]} is listed {len(raws)} times")
                on.setdefault(k, []).append(s["key"])
            s["names"] = counted
        all_keys = [s["key"] for s in seglist]
        partial = {k: v for k, v in on.items() if len(v) < len(all_keys)}
        hinted = set()
        for k, have in partial.items():
            if k in hinted:
                continue
            raw = next(iter(spellings[k].values()))[0]
            lacks = [x for x in all_keys if x not in have]
            hint = ""
            for k2, have2 in partial.items():
                if k2 != k and set(have2) == set(lacks) and difflib.SequenceMatcher(None, k, k2).ratio() >= 0.8:
                    hint = f"; possibly the same person as {next(iter(spellings[k2].values()))[0]} spelled differently"
                    hinted.add(k2)
            bad.append(f"passenger {raw} is on segment {', '.join(map(str, have))} but not on segment "
                       f"{', '.join(map(str, lacks))}{hint}")
        for k, forms in spellings.items():
            if len(forms) > 1:
                shown = "; ".join(f"'{raw}' on segment {sk}" for raw, sk in forms.values())
                warns.append(f"{ref}: one passenger spelled {len(forms)} ways ({shown}); same name once case, "
                             f"order and titles are set aside")
        pc_text = next((r.get("pax_count") for r in rs if r.get("pax_count")), "")
        if pc_text:
            try:
                pc = int(pc_text)
            except ValueError:
                pc = None
                nv.append(f"unreadable passenger count {pc_text!r}")
            if pc is not None:
                for s in seglist:
                    if len(s.get("names", {})) != pc:
                        bad.append(f"booking says {pc} passengers, segment {s['key']} has {len(s.get('names', {}))}")
        # --- index for duplicates across bookings ---
        for s in seglist:
            if s["dep"] is None:
                continue
            ident = (s["flight"], s["dep"].date().isoformat(), s["origin"]) if s["flight"] else \
                (s["origin"], s["dest"], s["dep"].isoformat())
            shown = (f"{s['flight']} {s['dep'].date()} {s['origin']}-{s['dest']}" if s["flight"]
                     else f"{s['origin']}-{s['dest']} {show(s['dep'])}")
            for k, raws in s.get("names", {}).items():
                dup_index.setdefault((k, ident), {"shown": shown, "name": raws[0], "refs": []})["refs"].append(ref)
        for b in bad:
            fails.append(f"{ref}: {b}")
        for n in nv:
            unverified.append(f"{ref}: {n}")
        if bad or nv:
            flagged.add(ref)

    dup_refs = set()
    for (k, ident), d in dup_index.items():
        refs = sorted(set(d["refs"]))
        if len(refs) > 1:
            dup_refs.update(refs)
            fails.append(f"duplicate booking: {d['name']} on {d['shown']} is in {' and '.join(refs)}")
    clean = len(bookings) - len(flagged | dup_refs)

    print(f"checked and fine: {clean} of {len(bookings)} bookings")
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
    if naive_seen:
        print("note: times carry no UTC offset; connections are timed in local time at the same airport, "
              "segment durations are not checked")
    if unverified_rules and not args.rules:
        print(f"note: thresholds are mstack example values, not verified against any airport's published "
              f"minimum connection times ({', '.join(unverified_rules)}); pass your own with --rules")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those bookings are not a pass")
        return 2
    print(f"RESULT pass: {len(bookings)} bookings, segment order, connections, passengers and dates check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
