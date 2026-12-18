#!/usr/bin/env python3
"""Check that every required policy on a checklist exists as a file, names an owner, a version and an approval
date, and was reviewed within the review window (12 months by default) as of a date. Read-only.

  policy_coverage.py checklist.csv policies/ --as-of 2026-12-10
  policy_coverage.py checklist.json policies/ --as-of 2026-12-10 --register register.csv
  policy_coverage.py checklist.csv policies/ --as-of 2026-12-10 --out .mstack/policy-coverage.csv

The checklist (CSV or JSON) lists the required policies:
  CSV   a column "policy" (or name, title, document); optional "file" (path inside the folder) and
        "aliases" (other names, separated by ;)
  JSON  a list of names, a list of {"policy": ..., "file": ..., "aliases": [...]}, or
        {"policies": [...]} where an entry may also be {"value": "<name>", ...} as in
        references/example-checklist.json (an example only, not an official list).
A checklist row without "file" is matched to a file in the folder by name: the file name or the document's title,
compared without case, punctuation, the word "policy" and a version tag (infosec-policy-v2.md fits
"Infosec Policy").

Each policy file is read for its metadata: YAML-style front matter, "Key: value" lines near the top
(**Owner:** too), a two-column table row (| Owner | Security lead |), or in a .docx a key paragraph followed by
its value. Text files (.md .txt .rst .adoc .html) and .docx are read; other types (.pdf, .doc, .pages) are not, so
their metadata comes only from --register (a CSV with policy, owner, version, approved, reviewed, status), or the
policy is not verified. Keys it knows:
  owner     owner, policy owner, document owner, owned by
  version   version, revision, rev, document version
  approved  approved, approval date, approved on, date approved, approved date
  reviewed  last reviewed, reviewed, review date, last review, reviewed on, last review date
  status    status (draft, superseded, retired ... mean not approved)
If there is no review date, the approval date counts as the last review.

Per required policy:
  FAIL          no file found; the file the checklist names does not exist; owner, version or approval date
                missing (or a placeholder such as TBD); status not approved (draft ...); approval or review
                date after --as-of; last review older than the window before --as-of
  NOT VERIFIED  the file type cannot be read and --register has no row for it; a date it cannot read;
                more than one file matches the name
  WARN          next review due within --due-days; review date before the approval date
  INFO          files in the folder that are not on the checklist
Thresholds come from references/review-rules.json (values not verified against a standard; see that file).

This checks the documents the user gives against the user's checklist. It does not judge whether a policy's
content meets SOC 2, ISO/IEC 27001 or any law, and it is not audit or legal advice.

--out writes the findings to a NEW CSV file and refuses to overwrite one. No network.

Exit codes: 0 = pass, 1 = fail, 2 = not verified (something could not be checked) or blocked (no checklist,
            no folder, a bad --as-of, a checklist without a policy column). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "review-rules.json"

TEXT_TYPES = {".md", ".markdown", ".txt", ".rst", ".adoc", ".html", ".htm"}
DOCX_TYPES = {".docx"}

KEYS = {
    "owner": ["owner", "policy_owner", "document_owner", "owned_by"],
    "version": ["version", "revision", "rev", "document_version", "policy_version"],
    "approved": ["approved", "approval_date", "approved_on", "date_approved", "approved_date", "date_of_approval"],
    "reviewed": ["last_reviewed", "reviewed", "review_date", "last_review", "reviewed_on", "last_review_date",
                 "last_reviewed_on", "date_reviewed"],
    "status": ["status", "document_status"],
    "title": ["title", "policy_name", "document_title", "name"],
}
KEY_OF = {alias: canon for canon, names in KEYS.items() for alias in names}
CHECKLIST_COLS = {
    "policy": ["policy", "policy_name", "name", "title", "document", "required_policy"],
    "file": ["file", "path", "filename", "file_name"],
    "aliases": ["aliases", "alias", "also_called"],
}
REGISTER_COLS = {"policy": CHECKLIST_COLS["policy"], "file": CHECKLIST_COLS["file"]}
REGISTER_COLS.update({k: v for k, v in KEYS.items() if k != "title"})
DROP_WORDS = {"policy", "policies", "the", "and", "of", "for", "doc", "document", "final", "approved"}


def norm_key(text):
    text = re.sub(r"[*_`]+", " ", str(text))
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def norm_name(text):
    words = re.sub(r"[^a-z0-9]+", " ", str(text).lower().replace("&", " and ")).split()
    kept = [w for w in words if w not in DROP_WORDS and not re.fullmatch(r"v\d+(\d|_)*|rev\d+", w)]
    return " ".join(kept)


def load_rules():
    data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    return {k: v["value"] for k, v in data.items() if isinstance(v, dict) and "value" in v}


def pick(headers, wanted):
    normed = {norm_key(h): h for h in headers if h is not None}
    found = {}
    for canon, names in wanted.items():
        for n in names:
            if n in normed:
                found[canon] = normed[n]
                break
    return found


def read_checklist(path):
    """Return (items, problem). items: dicts with policy, file, aliases."""
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = data.get("policies", data.get("required", [])) if isinstance(data, dict) else data
        if not isinstance(entries, list):
            return [], "the JSON checklist has no list of policies"
        items = []
        for e in entries:
            if isinstance(e, str):
                items.append({"policy": e.strip(), "file": "", "aliases": []})
            elif isinstance(e, dict):
                name = e.get("policy") or e.get("name") or e.get("title") or e.get("value") or ""
                aliases = e.get("aliases") or []
                if isinstance(aliases, str):
                    aliases = [a for a in aliases.split(";")]
                items.append({"policy": str(name).strip(), "file": str(e.get("file") or "").strip(),
                              "aliases": [str(a).strip() for a in aliases if str(a).strip()]})
        return [i for i in items if i["policy"]], None
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = pick(headers, CHECKLIST_COLS)
    if "policy" not in cols:
        return [], f"no policy column in {path.name}; columns seen: {', '.join(headers) or '(none)'}"
    items = []
    for row in rows:
        name = (row.get(cols["policy"]) or "").strip()
        if not name:
            continue
        f = (row.get(cols["file"]) or "").strip() if "file" in cols else ""
        al = (row.get(cols["aliases"]) or "") if "aliases" in cols else ""
        items.append({"policy": name, "file": f, "aliases": [a.strip() for a in al.split(";") if a.strip()]})
    return items, None


def read_register(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = pick(headers, REGISTER_COLS)
    if "policy" not in cols and "file" not in cols:
        return None, f"no policy or file column in {path.name}; columns seen: {', '.join(headers) or '(none)'}"
    reg = {}
    for row in rows:
        rec = {k: (row.get(c) or "").strip() for k, c in cols.items()}
        for key in ("policy", "file"):
            if rec.get(key):
                reg[(key, norm_name(rec[key]) if key == "policy" else rec[key].lower())] = rec
    return reg, None


def parse_lines(lines):
    """Metadata from lines of text: front matter, Key: value lines, | Key | Value | rows, key line + value line."""
    meta = {}
    start = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, min(len(lines), 80)):
            if lines[i].strip() in ("---", "..."):
                start = i + 1
                break
            m = re.match(r"\s*([A-Za-z][\w \-]*?)\s*:\s*(.*)$", lines[i])
            if m and norm_key(m.group(1)) in KEY_OF:
                meta.setdefault(KEY_OF[norm_key(m.group(1))], m.group(2).strip().strip("\"'"))
    head = lines[start:start + 80]
    for i, raw in enumerate(head):
        line = raw.strip()
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) >= 2 and norm_key(cells[0]) in KEY_OF and not set(cells[1]) <= set("-: "):
                meta.setdefault(KEY_OF[norm_key(cells[0])], re.sub(r"[*_`]", "", cells[1]).strip())
            continue
        m = re.match(r"^[-*>\s]*(\*\*|__)?([A-Za-z][\w \-]*?)(:\s*(\*\*|__)|(\*\*|__)\s*:|:)\s*(.*)$", line)
        if m and norm_key(m.group(2)) in KEY_OF:
            meta.setdefault(KEY_OF[norm_key(m.group(2))], re.sub(r"[*_`]", "", m.group(6)).strip())
            continue
        if norm_key(line) in KEY_OF and i + 1 < len(head) and head[i + 1].strip():
            meta.setdefault(KEY_OF[norm_key(line)], head[i + 1].strip())
    if "title" not in meta:
        for raw in head:
            m = re.match(r"^#\s+(.+)$", raw.strip())
            if m:
                meta["title"] = m.group(1).strip()
                break
    return meta


def read_docx(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", "replace")
    paras = []
    for p in re.split(r"</w:p>", xml):
        text = "".join(re.findall(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>", p))
        text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
        if text.strip():
            paras.append(text)
    return paras


def read_meta(path):
    """Return (meta, problem). problem is set when the file cannot be read."""
    ext = path.suffix.lower()
    try:
        if ext in TEXT_TYPES:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            if ext in (".html", ".htm"):
                text = re.sub(r"<(br|/p|/tr|/h\d|/li|/div)[^>]*>", "\n", text, flags=re.I)
                text = re.sub(r"</t[dh]>\s*<t[dh][^>]*>", " | ", text, flags=re.I)
                text = re.sub(r"<[^>]+>", "", text)
            return parse_lines(text.splitlines()), None
        if ext in DOCX_TYPES:
            return parse_lines(read_docx(path)), None
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        return {}, f"cannot read {path.name}: {exc}"
    return {}, f"{path.name} is a {ext or 'file with no extension'}, which this script cannot read"


def parse_date(text, fmt):
    s = str(text).strip()
    if fmt == "%Y-%m-%d":
        s = s[:10]
    return datetime.datetime.strptime(s, fmt).date()


def add_months(d, n):
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    days = [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return datetime.date(y, m, min(d.day, days[m - 1]))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("checklist", help="CSV or JSON list of required policies")
    p.add_argument("folder", help="folder holding the policy documents (searched recursively)")
    p.add_argument("--as-of", required=True, help="the date the check is for, YYYY-MM-DD (an audit date or today)")
    p.add_argument("--register", help="CSV of policy metadata (policy, owner, version, approved, reviewed, status) "
                                      "used for fields a file does not give, e.g. for PDFs")
    p.add_argument("--window-months", type=int, help="review window in months (default from references/review-rules.json)")
    p.add_argument("--due-days", type=int, help="warn when the next review is due within this many days")
    p.add_argument("--date-format", default="%Y-%m-%d", help="strptime format of dates in the documents (default %%Y-%%m-%%d)")
    p.add_argument("--out", help="write findings to this NEW CSV file (refuses to overwrite)")
    args = p.parse_args()

    try:
        as_of = datetime.date.fromisoformat(args.as_of)
    except ValueError:
        print(f"blocked: --as-of {args.as_of!r} is not YYYY-MM-DD")
        return 2
    checklist, folder = pathlib.Path(args.checklist), pathlib.Path(args.folder)
    if not checklist.is_file():
        print(f"blocked: checklist {checklist} does not exist")
        return 2
    if not folder.is_dir():
        print(f"blocked: policy folder {folder} does not exist or is not a folder")
        return 2
    out = pathlib.Path(args.out) if args.out else None
    if out and out.exists():
        print(f"blocked: {out} exists; this script does not overwrite files, pick a new name")
        return 2
    try:
        rules = load_rules()
    except (OSError, ValueError, KeyError) as exc:
        print(f"blocked: cannot read {RULES_FILE}: {exc}")
        return 2
    window = args.window_months if args.window_months is not None else int(rules["review_window_months"])
    due_days = args.due_days if args.due_days is not None else int(rules["due_soon_days"])
    placeholders = {str(x).lower() for x in rules.get("placeholders", [])}
    not_approved = {str(x).lower() for x in rules.get("not_approved_status", [])}
    if window < 1:
        print("blocked: --window-months must be at least 1")
        return 2

    try:
        items, problem = read_checklist(checklist)
    except (OSError, ValueError, csv.Error) as exc:
        print(f"blocked: cannot read the checklist {checklist}: {exc}")
        return 2
    if problem:
        print(f"blocked: {problem}")
        return 2
    if not items:
        print(f"blocked: no policies listed in {checklist}")
        return 2
    register = {}
    if args.register:
        try:
            register, problem = read_register(pathlib.Path(args.register))
        except (OSError, ValueError, csv.Error) as exc:
            print(f"blocked: cannot read the register {args.register}: {exc}")
            return 2
        if problem:
            print(f"blocked: {problem}")
            return 2

    cutoff = add_months(as_of, -window)
    files = sorted(f for f in folder.rglob("*") if f.is_file() and not any(part.startswith(".") for part in
                                                                             f.relative_to(folder).parts))
    metas = {f: read_meta(f) for f in files}
    print(f"policy coverage: {len(items)} required policies from {checklist.name}; {len(files)} files in {folder}")
    print(f"as of {as_of}: reviewed on or after {cutoff} counts as current (window {window} months; "
          f"warn {due_days} days ahead)")
    if args.window_months is None:
        print(f"note: the {window}-month window is a common audit expectation, not verified against a standard "
              "text; see references/review-rules.json")

    used, findings = set(), []
    oks, fails, unverified, warns = [], [], [], []
    levels = {i["policy"]: set() for i in items}

    def add(level, policy, text, fname=""):
        findings.append({"level": level, "policy": policy, "file": fname, "finding": text})
        levels.setdefault(policy, set()).add(level)
        {"OK": oks, "FAIL": fails, "NOT VERIFIED": unverified, "WARN": warns}[level].append(f"{policy}: {text}")

    for item in items:
        name = item["policy"]
        if item["file"]:
            target = folder / item["file"]
            if not target.is_file():
                add("FAIL", name, f"the checklist names {item['file']}, which does not exist in {folder.name}/",
                    item["file"])
                continue
            matches = [f for f in files if f.resolve() == target.resolve()] or [target]
        else:
            wanted = {norm_name(name)} | {norm_name(a) for a in item["aliases"]}
            wanted.discard("")
            matches = [f for f in files if norm_name(f.stem) in wanted
                       or norm_name(metas[f][0].get("title", "")) in wanted]
        if not matches:
            add("FAIL", name, "missing: no file found for this policy (matched by file name and title)")
            continue
        if len(matches) > 1:
            add("NOT VERIFIED", name, f"{len(matches)} files match ({', '.join(str(m.relative_to(folder)) for m in matches)}); "
                                      "name the right one in the checklist's file column")
            used.update(matches)
            continue
        f = matches[0]
        used.add(f)
        rel = str(f.relative_to(folder)) if f.is_relative_to(folder) else str(f)
        meta, read_problem = metas.get(f) or read_meta(f)
        meta = dict(meta)
        reg = register.get(("file", rel.lower())) or register.get(("file", f.name.lower())) or \
            register.get(("policy", norm_name(name)))
        from_register = []
        if reg:
            for k in ("owner", "version", "approved", "reviewed", "status"):
                if not meta.get(k) and reg.get(k):
                    meta[k] = reg[k]
                    from_register.append(k)
        if read_problem and not from_register:
            add("NOT VERIFIED", name, f"{read_problem}; give a text or .docx copy, or a --register row", rel)
            continue

        bad, nv, warn = [], [], []
        for k in ("owner", "version"):
            if (meta.get(k) or "").strip().lower() in placeholders:
                bad.append(f"no {k}" + (f" (says {meta[k]!r})" if (meta.get(k) or "").strip() else ""))
        status = (meta.get("status") or "").strip()
        if status.lower() in not_approved:
            bad.append(f"status is {status!r}, not an approved policy")
        dates = {}
        for k, label in (("approved", "approval date"), ("reviewed", "review date")):
            raw = (meta.get(k) or "").strip()
            if raw.lower() in placeholders:
                if k == "approved":
                    bad.append("no approval date")
                continue
            try:
                dates[k] = parse_date(raw, args.date_format)
            except ValueError:
                nv.append(f"{label} {raw!r} is not a date in {args.date_format}")
                continue
            if dates[k] > as_of:
                bad.append(f"{label} {dates[k]} is after the as-of date {as_of}")
        last = dates.get("reviewed") or dates.get("approved")
        if "approved" in dates and "reviewed" in dates and dates["reviewed"] < dates["approved"]:
            warn.append(f"review date {dates['reviewed']} is before the approval date {dates['approved']}")
        if last and last <= as_of:
            due = add_months(last, window)
            basis = "last reviewed" if "reviewed" in dates else "approved (no review date)"
            if last < cutoff:
                bad.append(f"stale: {basis} {last}, more than {window} months before {as_of} (review was due {due})")
            elif (due - as_of).days <= due_days:
                warn.append(f"next review due {due}, within {due_days} days")

        src = f" [from register: {', '.join(from_register)}]" if from_register else ""
        for b in bad:
            add("FAIL", name, f"{rel}: {b}{src}", rel)
        for n in nv:
            add("NOT VERIFIED", name, f"{rel}: {n}{src}", rel)
        for w in warn:
            add("WARN", name, f"{rel}: {w}", rel)
        if not bad and not nv:
            add("OK", name, f"{rel}, owner {meta['owner']}, version {meta['version']}, approved {dates.get('approved')}, "
                            f"last review {last}, next due {add_months(last, window)}{src}", rel)

    extra = [str(f.relative_to(folder)) for f in files if f not in used]
    failed_policies = [n for n, lv in levels.items() if "FAIL" in lv]
    nv_policies = [n for n, lv in levels.items() if "NOT VERIFIED" in lv and "FAIL" not in lv]
    ok_count = len(items) - len(failed_policies) - len(nv_policies)
    print(f"current and complete: {ok_count} of {len(items)} required policies")
    for x in oks:
        print(f"  ok   {x}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    if extra:
        print(f"INFO files not on the checklist: {', '.join(extra)}")
    print("note: this checks presence, metadata and review dates only, not whether a policy's content meets "
          "SOC 2, ISO/IEC 27001 or any law; not audit or legal advice")

    if out:
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            with open(out, "x", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=["level", "policy", "file", "finding"])
                w.writeheader()
                w.writerows(findings)
            print(f"findings written to {out}")
        except FileExistsError:
            print(f"blocked: {out} exists; this script does not overwrite files")
            return 2
        except OSError as exc:
            print(f"blocked: cannot write {out}: {exc}")
            return 2

    if fails:
        print(f"RESULT fail: {len(failed_policies)} of {len(items)} required policies fail "
              f"({', '.join(failed_policies)})" + (f"; {len(nv_policies)} not verified" if nv_policies else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(nv_policies)} of {len(items)} policies could not be checked "
              f"({', '.join(nv_policies)}); those are not a pass")
        return 2
    print(f"RESULT pass: all {len(items)} required policies exist, name an owner, version and approval date, "
          f"and were reviewed on or after {cutoff}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
