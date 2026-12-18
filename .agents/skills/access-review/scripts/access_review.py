#!/usr/bin/env python3
"""Review user access lists against an HR roster and a role matrix: leavers, rights beyond the role, shared
accounts and admins without approval. Read-only.

  access_review.py --access github.csv aws.csv --roster roster.csv --roles roles.csv
  access_review.py --access exports/ --roster roster.csv --roles roles.csv --approvals approvals.csv --as-of 2026-12-10
  access_review.py --access all.csv --roster hr.csv --roles matrix.csv --map access.user="Login" --out findings.csv

Inputs (CSV, one header row; columns are found by common names, --map kind.canonical=header names one it missed):
  --access    one or more access lists, or folders of .csv files. One row per account and entitlement.
              access.system       which system (if missing, the file name is used: github.csv -> github)
              access.user         the account: email, login or user id                          required
              access.entitlement  role, group or permission; several may be split by ";" or "|"  required
              access.status       enabled / disabled (empty counts as enabled, and is said so)
              access.account_type person / shared / service (optional)
              access.approved_by  who approved this access (optional; also see --approvals)
              access.last_login   last sign-in date (optional; old dates give a warning)
  --roster    the HR roster: roster.email and/or roster.username, roster.job_role (required),
              roster.status (active / leaver / terminated ...), roster.end_date, roster.name
  --roles     the role matrix: roles.job_role, roles.system, roles.entitlement. One row per allowed entitlement;
              "*" allows any entitlement on that system for that role. A role with no row for a system is
              allowed nothing there. Several entitlements may be split by ";" or "|".
  --approvals optional: approvals.system, approvals.user, approvals.entitlement (blank = any),
              approvals.approved_by (required for the row to count), approvals.expires (an expired one does not count)

What it checks, per enabled account and entitlement, as of --as-of (default today):
  leaver        the person left (roster status, or end date before --as-of) but the account is enabled   FAIL
  beyond role   the entitlement is not in the role matrix for the person's job role on that system      FAIL
  admin         an admin entitlement (references/account-rules.json admin_words) with no approval      FAIL
  shared        an account that matches nobody on the roster and looks shared or is typed shared,
                with no approval naming who owns it                                                   FAIL
  service       a service account (typed, or by name) with no approval                                FAIL
  not on roster an account that matches nobody on the roster and is not shared or service              FAIL
  unknown role  a job role missing from the matrix, or a system no role in the matrix covers           NOT VERIFIED
  ambiguous     an account that matches more than one person                                          NOT VERIFIED
  dormant       last sign-in older than --dormant-days                                                 warning
Disabled accounts are counted and not checked. Leavers whose end date is after --as-of are listed for information.
Accounts match people by email or username (case ignored), else by the part of an email before "@" when that
is unique.

The checks compare your own lists with each other. The word lists in references/account-rules.json are mstack
defaults (verified false). Framed against AICPA TSC 2017 (rev. 2022) CC6.1-CC6.3 and ISO/IEC 27001:2022 Annex A
5.15, 5.16, 5.18, 8.2; that mapping is not verified. Not audit, legal or professional advice: a qualified person
(your auditor or security lead) signs off.

--out writes a new CSV of findings and refuses to overwrite an existing file.

Exit codes: 0 = pass, 1 = fail (any FAIL above), 2 = not verified (an unknown role or system, an ambiguous match,
            an unreadable date) or blocked (a file missing, no rows, a required column it cannot find, a bad
            option). The last line printed is the result.
"""
import argparse
import csv
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "account-rules.json"

ALIASES = {
    "access": {
        "system": ["system", "application", "app", "platform", "resource", "tool"],
        "user": ["user", "username", "user_name", "login", "account", "account_name", "user_id", "principal",
                 "email", "user_email", "upn"],
        "entitlement": ["entitlement", "entitlements", "role", "roles", "permission", "permissions", "access",
                        "access_level", "group", "groups", "privilege"],
        "status": ["status", "enabled", "active", "account_status", "state"],
        "account_type": ["account_type", "type", "kind", "user_type", "identity_type"],
        "approved_by": ["approved_by", "approver", "approval", "approval_ref", "ticket"],
        "last_login": ["last_login", "last_login_at", "last_sign_in", "last_signin", "last_seen", "last_activity",
                       "last_used"],
    },
    "roster": {
        "email": ["email", "work_email", "email_address", "mail", "upn"],
        "username": ["username", "user", "login", "user_id", "account", "employee_id", "id"],
        "name": ["name", "full_name", "employee_name", "display_name"],
        "job_role": ["job_role", "role", "job_title", "title", "position"],
        "status": ["status", "employment_status", "employee_status", "state"],
        "end_date": ["end_date", "termination_date", "leave_date", "leaving_date", "last_day", "exit_date", "left_on"],
    },
    "roles": {
        "job_role": ["job_role", "role", "job_title", "title", "position"],
        "system": ["system", "application", "app", "platform", "resource"],
        "entitlement": ["entitlement", "entitlements", "allowed", "allowed_access", "access", "permission",
                        "permissions", "access_level", "group"],
    },
    "approvals": {
        "system": ["system", "application", "app", "platform", "resource"],
        "user": ["user", "username", "account", "login", "email", "user_id"],
        "entitlement": ["entitlement", "role", "permission", "access", "group"],
        "approved_by": ["approved_by", "approver", "owner", "approved"],
        "expires": ["expires", "expires_on", "expiry", "valid_until", "end_date"],
    },
}
REQUIRED = {"access": ["user", "entitlement"], "roster": ["job_role"], "roles": ["job_role", "system", "entitlement"],
            "approvals": ["system", "user", "approved_by"]}


class Blocked(Exception):
    pass


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def key(text):
    return str(text or "").strip().lower()


def split_ents(text):
    return [p.strip() for p in re.split(r"[;|]", text or "") if p.strip()]


def parse_date(text):
    s = (text or "").strip()
    if not s:
        return None
    try:
        return datetime.date.fromisoformat(s[:10])
    except ValueError:
        raise ValueError(s)


def load_rules():
    data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    return {k: v["value"] for k, v in data.items() if isinstance(v, dict) and "value" in v}


def read_table(path, kind, mapping):
    """Return (rows as canonical dicts, columns found, headers seen)."""
    if not path.exists():
        raise Blocked(f"{kind} file {path} does not exist")
    if path.is_dir():
        raise Blocked(f"{kind} {path} is a folder; give a .csv file")
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        raw = list(reader)
    normed = {norm(h): h for h in headers}
    found = {}
    for canon, actual in mapping.get(kind, {}).items():
        if actual in headers:
            found[canon] = actual
        elif norm(actual) in normed:
            found[canon] = normed[norm(actual)]
        else:
            raise Blocked(f"--map {kind}.{canon}={actual!r}: no such column in {path.name}; columns seen: "
                          + ", ".join(headers))
    for canon, names in ALIASES[kind].items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    missing = [c for c in REQUIRED[kind] if c not in found]
    if kind == "roster" and "email" not in found and "username" not in found:
        missing.append("email or username")
    if missing:
        raise Blocked(f"{path.name}: no column for {', '.join(missing)}; columns seen: {', '.join(headers)}. "
                      f"Name it with --map {kind}.{missing[0].split()[0]}=\"<header>\"")
    rows = []
    for i, r in enumerate(raw, 2):
        row = {c: (r.get(h) or "").strip() for c, h in found.items()}
        if any(row.values()):
            row["_where"] = f"{path.name} row {i}"
            row["_file"] = path
            rows.append(row)
    return rows, found, headers


def word_hit(text, words):
    t = key(text)
    tokens = set(re.split(r"[^a-z0-9]+", t))
    for w in words:
        w = w.lower()
        if " " in w or "-" in w or "_" in w:
            if w in t:
                return w
        elif w in tokens or (len(w) >= 5 and w in t):
            return w
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--access", nargs="+", type=pathlib.Path, help="access list CSVs or folders of them")
    ap.add_argument("--roster", type=pathlib.Path, help="HR roster CSV")
    ap.add_argument("--roles", type=pathlib.Path, help="role matrix CSV")
    ap.add_argument("--approvals", type=pathlib.Path, help="optional approvals CSV")
    ap.add_argument("--as-of", help="review date YYYY-MM-DD (default today)")
    ap.add_argument("--dormant-days", type=int, help="warn when the last sign-in is older (default from references)")
    ap.add_argument("--map", action="append", default=[], metavar="KIND.CANONICAL=HEADER",
                    help="name a column, e.g. access.user=Login or roster.job_role=Title")
    ap.add_argument("--out", type=pathlib.Path, help="write findings to a NEW CSV (refuses to overwrite)")
    args = ap.parse_args()
    try:
        return run(args)
    except Blocked as exc:
        print(f"blocked: {exc}")
        return 2


def run(args):
    rules = load_rules()
    mapping = {}
    for m in args.map:
        if "=" not in m or "." not in m.split("=", 1)[0]:
            raise Blocked(f"--map {m!r}: use kind.canonical=header, e.g. access.user=Login")
        left, header = m.split("=", 1)
        kind, canon = left.split(".", 1)
        if kind not in ALIASES or canon not in ALIASES[kind]:
            raise Blocked(f"--map {m!r}: {left} is not a canonical name; kinds and names: "
                          + "; ".join(f"{k}: {' '.join(v)}" for k, v in ALIASES.items()))
        mapping.setdefault(kind, {})[canon] = header.strip().strip('"')
    if args.as_of:
        try:
            as_of = datetime.date.fromisoformat(args.as_of)
        except ValueError:
            raise Blocked(f"--as-of {args.as_of!r} is not a date (YYYY-MM-DD)")
    else:
        as_of = datetime.date.today()
    if not args.access:
        raise Blocked("no access lists given; pass --access <file.csv or folder>")
    if not args.roster:
        raise Blocked("no HR roster given; pass --roster roster.csv (leavers cannot be found without it)")
    if args.out and args.out.exists():
        raise Blocked(f"--out {args.out} exists; it is not overwritten, pick a new name")
    dormant_days = args.dormant_days if args.dormant_days is not None else int(rules["dormant_days"])

    files = []
    for p in args.access:
        if not p.exists():
            raise Blocked(f"access file {p} does not exist")
        files += sorted(x for x in p.glob("*.csv")) if p.is_dir() else [p]
    if not files:
        raise Blocked("no access lists: the folder has no .csv files")
    access = []
    for f in files:
        rows, found, _ = read_table(f, "access", mapping)
        for r in rows:
            if not r.get("system"):
                r["system"] = f.stem
        access += rows
    if not access:
        raise Blocked("no accounts in the access lists")
    roster, roster_cols, _ = read_table(args.roster, "roster", mapping)
    if not roster:
        raise Blocked(f"{args.roster.name} has no people")
    matrix, matrix_rows = {}, 0
    if args.roles:
        mrows, _, _ = read_table(args.roles, "roles", mapping)
        for r in mrows:
            matrix.setdefault(key(r["job_role"]), {}).setdefault(key(r["system"]), set()).update(
                key(e) for e in split_ents(r["entitlement"]))
        matrix_rows = len(mrows)
        if not matrix:
            raise Blocked(f"{args.roles.name} has no rows")
    approvals = []
    if args.approvals:
        approvals, _, _ = read_table(args.approvals, "approvals", mapping)

    fails, unverified, warns, info, out_rows = [], [], [], [], []

    def finding(level, rule, system, user, text):
        line = f"{rule} {system} {user}: {text}"
        {"FAIL": fails, "NOT VERIFIED": unverified, "WARN": warns, "INFO": info}[level].append(line)
        out_rows.append({"level": level, "rule": rule, "system": system, "account": user, "detail": text})

    # roster index
    by_id, by_local = {}, {}
    leavers_soon = []
    for p in roster:
        p["_left"], p["_why"] = False, ""
        status = key(p.get("status"))
        try:
            end = parse_date(p.get("end_date"))
        except ValueError as exc:
            finding("NOT VERIFIED", "ROSTER", "-", p.get("email") or p.get("username"),
                    f"unreadable end date {exc} at {p['_where']}")
            end = None
        if status in [s.lower() for s in rules["leaver_statuses"]]:
            p["_left"], p["_why"] = True, f"roster status {p.get('status')}" + (f", end date {end}" if end else "")
        elif end and end < as_of:
            p["_left"], p["_why"] = True, f"end date {end}" + (f" (status still says {p.get('status')})" if status else "")
        elif end:
            leavers_soon.append((p, end))
        for c in ("email", "username"):
            v = key(p.get(c))
            if v:
                by_id.setdefault(v, []).append(p)
        if p.get("email") and "@" in p["email"]:
            by_local.setdefault(key(p["email"]).split("@")[0], []).append(p)

    def who(p):
        return p.get("name") or p.get("email") or p.get("username")

    def match(user):
        u = key(user)
        hits = by_id.get(u, [])
        how = ""
        if not hits and "@" in u:
            hits = by_id.get(u.split("@")[0], [])
            how = "by username before @"
        if not hits and "@" not in u:
            hits = by_local.get(u, [])
            how = "by email before @"
        uniq = list({id(p): p for p in hits}.values())
        return uniq, how

    def approval_for(system, user, ent, row):
        if row.get("approved_by"):
            return row["approved_by"], ""
        for a in approvals:
            if key(a["system"]) != key(system) or key(a["user"]) != key(user):
                continue
            if a.get("entitlement") and key(a["entitlement"]) != key(ent):
                continue
            if not a.get("approved_by"):
                continue
            try:
                exp = parse_date(a.get("expires"))
            except ValueError:
                return None, f"approval at {a['_where']} has an unreadable expiry"
            if exp and exp < as_of:
                return None, f"approval by {a['approved_by']} expired {exp}"
            return a["approved_by"], ""
        return None, ""

    admin_words = rules["admin_words"]
    disabled = [s.lower() for s in rules["disabled_statuses"]]
    systems_in_matrix = {s for r in matrix.values() for s in r}
    checked = skipped = no_status = 0
    systems = set()
    seen_leaver = set()
    for row in access:
        system, user = row["system"], row["user"]
        if not user:
            finding("NOT VERIFIED", "ROW", system, "-", f"no account name at {row['_where']}")
            continue
        systems.add(key(system))
        if key(row.get("status")) in disabled:
            skipped += 1
            continue
        if not row.get("status"):
            no_status += 1
        ents = split_ents(row.get("entitlement"))
        if not ents:
            finding("NOT VERIFIED", "ROW", system, user, f"no entitlement at {row['_where']}")
            continue
        checked += 1
        try:
            last = parse_date(row.get("last_login"))
            if last and (as_of - last).days > dormant_days:
                finding("WARN", "DORMANT", system, user, f"last sign-in {last}, over {dormant_days} days before {as_of}")
        except ValueError as exc:
            finding("WARN", "DORMANT", system, user, f"unreadable last sign-in {exc}")
        people, how = match(user)
        atype = key(row.get("account_type"))
        if len(people) > 1:
            finding("NOT VERIFIED", "AMBIGUOUS", system, user,
                    "matches " + ", ".join(who(p) for p in people) + " on the roster")
            continue
        if not people or atype in rules["shared_types"] or atype in rules["service_types"]:
            if atype in rules["service_types"]:
                kind = "SERVICE"
            elif atype in rules["shared_types"]:
                kind = "SHARED"
            elif word_hit(user, rules["service_words"]):
                kind = "SERVICE"
            elif word_hit(user, rules["shared_words"]):
                kind = "SHARED"
            else:
                kind = None
            if kind is None:
                finding("FAIL", "NOT ON ROSTER", system, user,
                        f"matches nobody on the HR roster and is not marked shared or service ({'; '.join(ents)})")
                continue
            for ent in ents:
                approver, why = approval_for(system, user, ent, row)
                label = "shared account" if kind == "SHARED" else "service account"
                if approver:
                    finding("INFO", kind, system, user, f"{label} with {ent}, approved by {approver}")
                else:
                    finding("FAIL", kind, system, user,
                            f"{label} with {ent} and no approval naming an owner" + (f" ({why})" if why else ""))
            continue
        person = people[0]
        if how:
            finding("INFO", "MATCH", system, user, f"matched to {who(person)} {how}")
        if person["_left"]:
            k = (key(system), key(user))
            if k not in seen_leaver:
                seen_leaver.add(k)
                finding("FAIL", "LEAVER", system, user,
                        f"{who(person)} left ({person['_why']}) but the account is enabled with {'; '.join(ents)}")
            continue
        role = key(person.get("job_role"))
        for ent in ents:
            is_admin = word_hit(ent, admin_words)
            if not args.roles:
                pass
            elif not role:
                finding("NOT VERIFIED", "UNKNOWN ROLE", system, user, f"{who(person)} has no job role on the roster")
            elif role not in matrix:
                finding("NOT VERIFIED", "UNKNOWN ROLE", system, user,
                        f"job role {person.get('job_role')!r} is not in the role matrix, so {ent} is not checked")
            elif key(system) not in systems_in_matrix:
                finding("NOT VERIFIED", "UNKNOWN SYSTEM", system, user,
                        f"no role in the matrix covers {system}, so {ent} is not checked")
            else:
                allowed = matrix[role].get(key(system), set())
                if "*" not in allowed and key(ent) not in allowed:
                    finding("FAIL", "BEYOND ROLE", system, user,
                            f"{ent} is not allowed for {person.get('job_role')} (allowed on {system}: "
                            f"{', '.join(sorted(allowed)) or 'nothing'})")
            if is_admin:
                approver, why = approval_for(system, user, ent, row)
                if approver:
                    finding("INFO", "ADMIN", system, user, f"admin entitlement {ent} approved by {approver}")
                else:
                    finding("FAIL", "ADMIN NO APPROVAL", system, user,
                            f"admin entitlement {ent} has no approval" + (f" ({why})" if why else ""))

    for p, end in leavers_soon:
        finding("INFO", "LEAVING", "-", p.get("email") or p.get("username"),
                f"{who(p)} leaves on {end}; review their access then")
    if not args.roles:
        finding("NOT VERIFIED", "ROLE MATRIX", "-", "-", "no --roles file, so rights beyond role were not checked")

    print(f"access-review as of {as_of}")
    print(f"read: {len(files)} access file(s), {len(access)} rows on {len(systems)} system(s); roster {len(roster)} "
          f"people; role matrix {matrix_rows} row(s); approvals {len(approvals)} row(s)")
    print(f"checked: {checked} enabled account row(s); {skipped} disabled skipped"
          + (f"; {no_status} with no status counted as enabled" if no_status else ""))
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: compares your access lists, roster and role matrix with each other; word lists in "
          "references/account-rules.json are mstack defaults (unverified). Framed against AICPA TSC 2017 (rev. 2022) "
          "CC6.1-CC6.3 and ISO/IEC 27001:2022 A.5.15, 5.16, 5.18, 8.2 (mapping unverified). Not audit or legal "
          "advice; a qualified person signs off.")
    if args.out:
        with open(args.out, "x", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["level", "rule", "system", "account", "detail"])
            w.writeheader()
            w.writerows(out_rows)
        print(f"wrote {args.out} ({len(out_rows)} finding(s))")
    if fails:
        counts = {}
        for r in out_rows:
            if r["level"] == "FAIL":
                counts[r["rule"].lower()] = counts.get(r["rule"].lower(), 0) + 1
        print(f"RESULT fail: {len(fails)} problem(s) (" + ", ".join(f"{v} {k}" for k, v in counts.items()) + ")"
              + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those accounts are not a pass")
        return 2
    print(f"RESULT pass: {checked} enabled account row(s) on {len(systems)} system(s): no leavers, nothing beyond "
          "role, no unapproved admin, shared or service accounts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
