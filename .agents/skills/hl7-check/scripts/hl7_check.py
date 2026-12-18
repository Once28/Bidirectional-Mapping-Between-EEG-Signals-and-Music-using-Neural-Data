#!/usr/bin/env python3
"""Check HL7 v2 messages: the MSH header parses, segments follow the message type's order, required fields
are filled, and timestamps use the HL7 format. Read-only: it never changes the files it reads.

  hl7_check.py feed.hl7                     one file; several messages per file are fine
  hl7_check.py messages/                    every .hl7 .txt .msg .er7 file in a folder (not subfolders)
  hl7_check.py feed.hl7 --structures my-structures.json --fields my-fields.json

What it checks, per message:
  parse      the message starts with MSH; MSH-1 (the field separator) is one character that is not a
             letter, digit or space; MSH-2 holds 4 or 5 distinct encoding characters; every segment id is
             three capitals or digits (MLLP framing bytes and \\r, \\n or \\r\\n segment ends are accepted)
  order      the segment ids match the structure for the message type in MSH-9 (looked up as MSH-9.3,
             then code^event, then code) from references/message-structures.json; it names missing
             required segments, segments the structure does not have, and otherwise reports the order.
             Z-segments (site-specific) are left out of the order check and listed as a warning.
  required   the fields in references/fields.json "required" are not empty (and not the HL7 null "")
             in every segment that is present
  dates      the fields in "timestamps" read as YYYY[MM[DD[HH[MM[SS[.S..S]]]]]][+/-ZZZZ], with real
             months, days, hours, minutes, seconds and offsets; each repetition is checked
A message type with no structure in the table is reported as not verified for the order check; the other
checks still run. Duplicate MSH-10 control ids across the set are a warning.

Privacy: values outside MSH are never printed. A bad value is shown as its shape (9 for a digit, A for a
letter), so a date of birth or a record number does not reach the output.

The structures and field lists are a small, simplified subset written from memory of HL7 v2.5.1 and are
marked unverified; replace them with your interface specification. This is a structure check, not
clinical, legal or compliance advice; a qualified interface analyst signs off.

Structures file (JSON): {"structures": {"ADT_A01": {"value": "MSH EVN PID [PD1] PV1"}, "ADT^A04":
{"value": "ADT_A01"}}} where SEG is required, [x] optional, {x} one or more, [{x}] zero or more.
Fields file (JSON): {"required": {"value": ["PID-3"]}, "timestamps": {"value": ["MSH-7"]}}.

Exit codes: 0 = pass, 1 = fail (a parse, order, required-field or timestamp problem),
            2 = not verified (a message type with no structure) or blocked (no path, no HL7 messages,
                an unreadable structures or fields file). The last line printed is the result.
"""
import argparse
import calendar
import collections
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
REF = HERE.parent / "references"
EXTS = {".hl7", ".txt", ".msg", ".er7"}
SEG_ID = re.compile(r"^[A-Z][A-Z0-9]{2}$")
TS = re.compile(r"(\d{4})(?:(\d{2})(?:(\d{2})(?:(\d{2})(?:(\d{2})(?:(\d{2})(\.\d{1,4})?)?)?)?)?)?([+-]\d{4})?")


def shape(value):
    s = re.sub(r"[A-Za-z]", "A", re.sub(r"\d", "9", value))
    return s if len(s) <= 30 else s[:30] + "..."


def ts_problem(v):
    m = TS.fullmatch(v)
    if not m:
        return "not an HL7 timestamp YYYY[MM[DD[HH[MM[SS]]]]][+/-ZZZZ]"
    y, mo, d, h, mi, s, _frac, tz = m.groups()
    if mo is not None and not 1 <= int(mo) <= 12:
        return "month out of range"
    if d is not None and not 1 <= int(d) <= calendar.monthrange(int(y), int(mo))[1]:
        return "day does not exist in that month"
    if h is not None and int(h) > 23:
        return "hour out of range"
    if mi is not None and int(mi) > 59:
        return "minute out of range"
    if s is not None and int(s) > 59:
        return "second out of range"
    if tz is not None and (int(tz[1:3]) > 14 or int(tz[3:]) > 59):
        return "time zone offset out of range"
    return None


def compile_structure(text):
    """Turn 'MSH [{SFT}] EVN' into a regex over 'MSH|SFT|EVN|'. Returns (regex, required segs, all segs)."""
    out, depth_opt, stack, required, allsegs = [], 0, [], [], set()
    for tok in re.findall(r"\[|\]|\{|\}|[A-Z][A-Z0-9]{2}", text):
        if tok in "[{":
            stack.append(tok)
            depth_opt += tok == "["
            out.append("(?:")
        elif tok in "]}":
            if not stack:
                raise ValueError("unbalanced brackets")
            opener = stack.pop()
            if (opener, tok) not in (("[", "]"), ("{", "}")):
                raise ValueError("mismatched brackets")
            depth_opt -= opener == "["
            out.append(")?" if tok == "]" else ")+")
        else:
            out.append(tok + r"\|")
            allsegs.add(tok)
            if depth_opt == 0 and tok not in required:
                required.append(tok)
    if stack:
        raise ValueError("unbalanced brackets")
    return re.compile("".join(out)), required, allsegs


def load_structures(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    table = data.get("structures", data)
    raw = {}
    for key, val in table.items():
        raw[key.strip().upper()] = (val.get("value") if isinstance(val, dict) else val).strip()
    out = {}
    for key, text in raw.items():
        name = text.upper() if " " not in text and text.upper() in raw else key
        body = raw[name]
        out[key] = (name, body, compile_structure(body))
    return out, data.get("hl7_version")


def load_fields(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    def ids(name):
        v = data.get(name, {})
        v = v.get("value", []) if isinstance(v, dict) else v
        out = []
        for item in v:
            m = re.fullmatch(r"([A-Z][A-Z0-9]{2})-(\d+)", str(item).strip())
            if not m:
                raise ValueError(f"{item!r} is not SEG-n")
            out.append((m.group(1), int(m.group(2))))
        return out
    return ids("required"), ids("timestamps")


def split_messages(text):
    """Return a list of (first line number, [segments]); segments before the first MSH form a headless block."""
    text = text.lstrip("\ufeff").replace("\x0b", "").replace("\x1c", "")
    msgs, cur = [], None
    for n, seg in enumerate(re.split(r"\r\n|\r|\n", text), 1):
        if not seg.strip():
            continue
        if seg.startswith("MSH"):
            cur = (n, [seg])
            msgs.append(cur)
        elif cur is None:
            cur = (n, [seg])
            msgs.append(cur)
        else:
            cur[1].append(seg)
    return msgs


def field(parts, seg_id, n, sep):
    """HL7 field n of a split segment. For MSH, MSH-1 is the separator and MSH-2 is parts[1]."""
    if seg_id == "MSH":
        if n == 1:
            return sep
        idx = n - 1
    else:
        idx = n
    return parts[idx] if idx < len(parts) else ""


def check_message(segs, req_fields, ts_fields, structures):
    """Return (label bits, fails, not verified, warnings)."""
    fails, nv, warns = [], [], []
    head = segs[0]
    if not head.startswith("MSH"):
        return {}, [f"does not start with MSH (first segment id {shape(head[:3])!r}); not an HL7 v2 message"], nv, warns
    if len(head) < 8:
        return {}, ["MSH is too short to hold the field separator and encoding characters"], nv, warns
    sep = head[3]
    if sep.isalnum() or sep.isspace():
        return {}, [f"MSH-1 field separator {sep!r} is a letter, digit or space"], nv, warns
    parts = head.split(sep)
    enc = parts[1] if len(parts) > 1 else ""
    if len(enc) not in (4, 5) or len(set(enc)) != len(enc) or sep in enc or any(c.isalnum() or c.isspace() for c in enc):
        fails.append(f"MSH-2 encoding characters {enc!r} are not 4 or 5 distinct non-alphanumeric characters")
        return {}, fails, nv, warns
    comp, rep = enc[0], enc[1]
    info = {"control": field(parts, "MSH", 10, sep), "type": field(parts, "MSH", 9, sep),
            "version": field(parts, "MSH", 12, sep).split(comp)[0]}

    parsed, ids = [], []
    for i, seg in enumerate(segs, 1):
        sid = seg.split(sep, 1)[0]
        if not SEG_ID.match(sid):
            fails.append(f"segment {i}: id {shape(sid[:10])!r} is not three capitals or digits")
            continue
        parsed.append((sid, seg.split(sep)))
        ids.append(sid)

    # order
    t = info["type"].split(comp)
    code = t[0].strip().upper() if t else ""
    event = t[1].strip().upper() if len(t) > 1 else ""
    struct_id = t[2].strip().upper() if len(t) > 2 else ""
    key = next((k for k in (struct_id, f"{code}^{event}" if event else "", code) if k and k in structures), None)
    label = f"{code}^{event}" if event else code
    if not code:
        pass  # MSH-9 empty is reported by the required-field check
    elif key is None:
        nv.append(f"message type {label or '?'}"
                  + (f" (structure {struct_id})" if struct_id else "")
                  + " has no structure in the table; segment order not checked")
    else:
        target, body, (rx, required, allsegs) = structures[key]
        zsegs = [s for s in ids if s.startswith("Z")]
        if zsegs:
            warns.append(f"Z-segment(s) {', '.join(sorted(set(zsegs)))} left out of the order check")
        seq = [s for s in ids if not s.startswith("Z")]
        if not rx.fullmatch("".join(s + "|" for s in seq)):
            missing = [s for s in required if s not in seq]
            unknown = sorted({s for s in seq if s not in allsegs})
            if missing:
                fails.append(f"{label}: missing required segment(s) {', '.join(missing)}")
            if unknown:
                fails.append(f"{label}: segment(s) {', '.join(unknown)} not in the {target} structure")
            if not missing and not unknown:
                fails.append(f"{label}: segments out of order: got {' '.join(seq)}; {target} expects {body}")

    # required fields and timestamps
    present = collections.Counter()
    for sid, p in parsed:
        present[sid] += 1
        nth = f"{sid}[{present[sid]}]" if ids.count(sid) > 1 else sid
        for rs, rn in req_fields:
            if rs == sid:
                v = field(p, sid, rn, sep).strip()
                if v in ("", '""'):
                    fails.append(f"required field {rs}-{rn} is empty" + (f" in {nth}" if nth != sid else ""))
        for ts_seg, tn in ts_fields:
            if ts_seg == sid:
                v = field(p, sid, tn, sep)
                for r in v.split(rep):
                    val = r.split(comp)[0].strip()
                    if val in ("", '""'):
                        continue
                    why = ts_problem(val)
                    if why:
                        shown = repr(val) if sid == "MSH" else f"shape {shape(val)!r}"
                        fails.append(f"{ts_seg}-{tn}" + (f" in {nth}" if nth != sid else "")
                                     + f" {shown}: {why}")
    return info, fails, nv, warns


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="an HL7 v2 file, or a folder of .hl7 .txt .msg .er7 files")
    p.add_argument("--structures", default=str(REF / "message-structures.json"),
                   help="JSON table of message structures (default: the small example set in references/)")
    p.add_argument("--fields", default=str(REF / "fields.json"),
                   help="JSON lists of required and timestamp fields (default: references/fields.json)")
    args = p.parse_args()

    src = pathlib.Path(args.source)
    if not src.exists():
        print(f"blocked: {src} does not exist")
        return 2
    try:
        structures, table_version = load_structures(args.structures)
    except (OSError, ValueError, AttributeError) as exc:
        print(f"blocked: cannot read the structures file {args.structures}: {exc}")
        return 2
    try:
        req_fields, ts_fields = load_fields(args.fields)
    except (OSError, ValueError, AttributeError) as exc:
        print(f"blocked: cannot read the fields file {args.fields}: {exc}")
        return 2

    files = [src] if src.is_file() else sorted(f for f in src.iterdir() if f.is_file() and f.suffix.lower() in EXTS)
    print(f"checking {len(files)} file(s) from {src}")
    print(f"structures: {args.structures} ({len(structures)} entries, table version {table_version or 'not stated'}, unverified)")
    print(f"fields: {len(req_fields)} required, {len(ts_fields)} timestamp ({args.fields}, unverified)")
    fails, unverified, warns, oks = [], [], [], []
    total, any_msh = 0, False
    controls = collections.defaultdict(list)
    versions = collections.Counter()
    for f in files:
        try:
            raw = f.read_bytes()
        except OSError as exc:
            unverified.append(f"{f.name}: cannot be read ({exc})")
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
        msgs = split_messages(text)
        if not msgs:
            continue
        if any(seg[0].startswith("MSH") for _, seg in msgs):
            any_msh = True
        for idx, (line, segs) in enumerate(msgs, 1):
            total += 1
            info, bad, nv, w = check_message(segs, req_fields, ts_fields, structures)
            ctrl = info.get("control") or "?"
            tag = f"{f.name} message {idx} (line {line}" + (f", MSH-10 {ctrl}" if info else "") + \
                  (f", {info['type']}" if info.get("type") else "") + ")"
            if info.get("control"):
                controls[info["control"]].append(tag)
            if info.get("version"):
                versions[info["version"]] += 1
            fails += [f"{tag}: {b}" for b in bad]
            unverified += [f"{tag}: {n}" for n in nv]
            warns += [f"{tag}: {x}" for x in w]
            if not bad and not nv:
                oks.append(tag)
    if not any_msh:
        print(f"blocked: no HL7 v2 messages (no MSH segment) found in {src}")
        return 2
    for ctrl, tags in controls.items():
        if len(tags) > 1:
            warns.append(f"MSH-10 control id {ctrl} is used by {len(tags)} messages")
    for v, n in sorted(versions.items()):
        if table_version and v != table_version:
            warns.append(f"{n} message(s) say version {v} in MSH-12; the structure table is for {table_version}")

    print(f"checked and fine: {len(oks)} of {total} messages")
    for x in oks:
        print(f"  ok   {x}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    print("note: checked against a small simplified HL7 v2.5.1 subset (unverified); values outside MSH are shown as shapes only;"
          " not clinical or compliance advice")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s) in {total} message(s)"
              + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those messages are not a pass")
        return 2
    print(f"RESULT pass: {total} message(s), header, segment order, required fields and timestamps check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
