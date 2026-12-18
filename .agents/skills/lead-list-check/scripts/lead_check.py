#!/usr/bin/env python3
"""Check a lead list before outreach: duplicates, email syntax, a source and a lawful basis per lead, and
leads that must not be contacted. Read-only; no network.

  lead_check.py leads.csv --suppress do-not-contact.csv
  lead_check.py leads.csv --no-suppress                   say there is no do-not-contact list
  lead_check.py leads.csv --map email="E-mail address" --map consent="Lawful basis" --no-suppress
  lead_check.py leads.csv --suppress dnc.txt --countries-need-consent default --clean NEW_FILE

Input: a CSV with one lead per row. Columns are found by name: email, name (or first and last name),
company, domain, source, consent (lawful basis), country, opt_out. --map canonical="Header in file" overrides.

Checks:
  fail  an email that is not well formed (syntax only: no DNS or mailbox lookups)
  fail  the same email (lower-cased, trimmed) on more than one row
  fail  a lead with no source
  fail  a lead with no lawful basis, or one not in the allowed list (references/consent-bases.json or --allowed)
  fail  a lead on the --suppress list (an email, or a whole domain written as @domain or domain), or marked opted out
  warn  the same name at the same company under different emails (maybe one person twice)
  warn  role addresses (info@, sales@ ...) and free-mail domains, from references/
  warn  with --countries-need-consent: a lead in one of those countries whose basis is legitimate-interest

--clean NEW_FILE writes a copy without the failing rows and with only the first row of each duplicate email.
It refuses an existing file and never changes the input.

End states (the last line printed):
  RESULT pass               every check ran and nothing failed (warnings may be listed)
  RESULT fail: ...          at least one lead failed a check; the rows are listed by line number
  RESULT not verified: ...  a check could not run: no do-not-contact source (no --suppress, no opt_out
                            column, no --no-suppress), rows with the wrong number of cells, or
                            --countries-need-consent without a country column
  blocked: ...              no file, no email column, no rows, a missing --suppress file, --clean file exists
Exit codes: 0 pass, 1 fail, 2 not verified or blocked.

This checks the list against the rules you give it. It is not legal advice on email or privacy law.
"""
import argparse
import csv
import json
import pathlib
import re
import sys

REFS = pathlib.Path(__file__).resolve().parent.parent / "references"
LIST_LIMIT = 20

NAMES = {
    "email": ["email", "e-mail", "email address", "e-mail address", "mail", "work email", "business email"],
    "name": ["name", "full name", "contact name", "contact", "lead name", "person"],
    "first_name": ["first name", "firstname", "first", "given name"],
    "last_name": ["last name", "lastname", "last", "surname", "family name"],
    "company": ["company", "company name", "organisation", "organization", "account", "employer"],
    "domain": ["domain", "website", "company domain", "url"],
    "source": ["source", "lead source", "origin", "channel", "list source"],
    "consent": ["consent", "lawful basis", "legal basis", "basis", "consent basis", "permission", "gdpr basis"],
    "country": ["country", "country code", "location country", "nation"],
    "opt_out": ["opt out", "opt-out", "opted out", "unsubscribed", "do not contact", "dnc", "do not email"],
}
TRUTHY = {"yes", "y", "true", "1", "x", "opted out", "opted-out", "unsubscribed", "dnc", "do not contact"}
LOCAL = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
EMAIL_RE = re.compile(rf"^{LOCAL}@(?:{LABEL}\.)+[A-Za-z]{{2,24}}$")


def blocked(text):
    print(f"blocked: {text}")
    return 2


def ref_value(name, key):
    data = json.loads((REFS / name).read_text(encoding="utf-8"))
    return data[key]["value"]


def norm_header(text):
    return re.sub(r"[\s_]+", " ", (text or "").strip().lower())


def norm_basis(text):
    return re.sub(r"[\s_]+", "-", (text or "").strip().lower())


def find_columns(headers, maps):
    found, by_norm = {}, {norm_header(h): h for h in headers}
    for key, wanted in maps.items():
        if wanted not in headers:
            hit = by_norm.get(norm_header(wanted))
            if hit is None:
                return None, f"--map {key}=\"{wanted}\": no such column. Columns seen: {', '.join(headers)}"
            wanted = hit
        found[key] = wanted
    for key, names in NAMES.items():
        if key in found:
            continue
        for n in names:
            if n in by_norm:
                found[key] = by_norm[n]
                break
    return found, None


def load_suppress(path):
    emails, domains = set(), set()
    text = path.read_text(encoding="utf-8-sig")
    for row in csv.reader(text.splitlines()):
        if not row:
            continue
        value = row[0].strip().lower()
        if not value or value.startswith("#") or value in ("email", "domain", "address", "value"):
            continue
        if value.startswith("@"):
            domains.add(value[1:])
        elif "@" in value:
            emails.add(value)
        else:
            domains.add(value)
    return emails, domains


def show(label, items, kind):
    if not items:
        return
    print(f"{kind} {label}: {len(items)}")
    for item in items[:LIST_LIMIT]:
        print(f"  {item}")
    if len(items) > LIST_LIMIT:
        print(f"  ... and {len(items) - LIST_LIMIT} more")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", help="the lead list (CSV)")
    parser.add_argument("--map", action="append", default=[], metavar='KEY="Header"',
                        help="column for email, name, first_name, last_name, company, domain, source, consent, country, opt_out")
    parser.add_argument("--allowed", help="comma-separated lawful bases to accept instead of references/consent-bases.json")
    parser.add_argument("--suppress", help="do-not-contact file: one email, @domain or domain per line (or first CSV column)")
    parser.add_argument("--no-suppress", action="store_true", help="state that there is no do-not-contact list")
    parser.add_argument("--countries-need-consent", metavar="LIST",
                        help="'default' (references/consent-countries.json) or comma-separated country codes")
    parser.add_argument("--clean", metavar="NEW_FILE", help="write a cleaned copy to this NEW file (refuses to overwrite)")
    args = parser.parse_args()

    path = pathlib.Path(args.file)
    if not path.is_file():
        return blocked(f"no file at {path}")
    if path.suffix.lower() in (".xlsx", ".xls", ".numbers"):
        return blocked(f"{path.name} is a spreadsheet; export the sheet to CSV first")
    clean = pathlib.Path(args.clean) if args.clean else None
    if clean and clean.exists():
        return blocked(f"--clean file {clean} already exists; give a new file name")
    if clean and clean.resolve() == path.resolve():
        return blocked("--clean must be a new file, not the input")

    maps = {}
    for item in args.map:
        key, sep, value = item.partition("=")
        key = key.strip().lower().replace("-", "_")
        if not sep or key not in NAMES:
            return blocked(f"--map {item}: use KEY=\"Header\" with KEY one of {', '.join(NAMES)}")
        maps[key] = value.strip().strip('"')

    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return blocked(f"cannot read {path}: {exc}")
    rows = list(csv.reader(text.splitlines()))
    if not rows or not any(c.strip() for c in rows[0]):
        return blocked(f"{path.name} has no header row")
    headers = [h.strip() for h in rows[0]]
    cols, err = find_columns(headers, maps)
    if err:
        return blocked(err)
    if "email" not in cols:
        return blocked(f"no email column found. Columns seen: {', '.join(headers)}. Map it with --map email=\"<header>\"")

    suppress_emails, suppress_domains, suppress_note = set(), set(), None
    if args.suppress:
        sp = pathlib.Path(args.suppress)
        if not sp.is_file():
            return blocked(f"--suppress file {sp} not found")
        suppress_emails, suppress_domains = load_suppress(sp)
        suppress_note = f"{sp.name}: {len(suppress_emails)} emails, {len(suppress_domains)} domains"

    if args.allowed:
        allowed = {norm_basis(a) for a in args.allowed.split(",") if a.strip()}
        aliases = {}
        allowed_from = "--allowed"
    else:
        allowed = set(ref_value("consent-bases.json", "allowed"))
        aliases = ref_value("consent-bases.json", "aliases")
        allowed_from = "references/consent-bases.json (unverified convention)"

    need_consent = {}
    if args.countries_need_consent:
        if args.countries_need_consent.strip().lower() == "default":
            need_consent = ref_value("consent-countries.json", "countries")
        else:
            need_consent = {c.strip().upper(): c.strip().upper() for c in args.countries_need_consent.split(",") if c.strip()}
    country_names = {v.lower(): k for k, v in need_consent.items()}

    roles = set(ref_value("role-addresses.json", "role_local_parts"))
    free = set(ref_value("free-mail-domains.json", "free_mail_domains"))
    index = {h: i for i, h in enumerate(headers)}

    def cell(row, key):
        col = cols.get(key)
        if col is None:
            return ""
        i = index[col]
        return row[i].strip() if i < len(row) else ""

    fails = {"bad email": [], "duplicate email": [], "no source": [], "no lawful basis": [],
             "unknown lawful basis": [], "do not contact": []}
    warns = {"same name at same company": [], "role address": [], "free-mail address": [],
             "legitimate-interest in a consent country": []}
    ragged, data_rows, first_seen, person_seen, bad_lines = [], 0, {}, {}, set()
    keep = []

    for number, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        data_rows += 1
        if len(row) != len(headers):
            ragged.append(f"line {number}: {len(row)} cells, header has {len(headers)}")
        raw = cell(row, "email")
        email = raw.lower()
        failed = False
        if not EMAIL_RE.match(email) or ".." in email:
            fails["bad email"].append(f"line {number}: '{raw}'")
            failed = True
        elif email in first_seen:
            fails["duplicate email"].append(f"line {number}: {email} (first on line {first_seen[email]})")
            failed = True
        else:
            first_seen[email] = number
        local, _, domain = email.partition("@")
        if not cell(row, "source"):
            fails["no source"].append(f"line {number}: {email or raw}")
            failed = True
        basis_raw = cell(row, "consent")
        basis = aliases.get(norm_basis(basis_raw), norm_basis(basis_raw))
        if not basis_raw:
            fails["no lawful basis"].append(f"line {number}: {email or raw}")
            failed = True
        elif basis not in allowed:
            fails["unknown lawful basis"].append(f"line {number}: {email or raw} has '{basis_raw}'")
            failed = True
        opted = cell(row, "opt_out").lower() in TRUTHY
        if email in suppress_emails or (domain and domain in suppress_domains) or opted:
            why = "marked opted out" if opted else "on the do-not-contact list"
            fails["do not contact"].append(f"line {number}: {email} {why}")
            failed = True
        if failed:
            bad_lines.add(number)
        if EMAIL_RE.match(email):
            if local in roles:
                warns["role address"].append(f"line {number}: {email}")
            if domain in free:
                warns["free-mail address"].append(f"line {number}: {email}")
        name = cell(row, "name") or " ".join(x for x in (cell(row, "first_name"), cell(row, "last_name")) if x)
        company = cell(row, "company")
        if name and company:
            key = (re.sub(r"\s+", " ", name.lower()), re.sub(r"\s+", " ", company.lower()))
            if key in person_seen and person_seen[key][1] != email:
                warns["same name at same company"].append(
                    f"line {number}: {name} at {company} (also line {person_seen[key][0]} as {person_seen[key][1]})")
            else:
                person_seen.setdefault(key, (number, email))
        if need_consent and basis == "legitimate-interest":
            country = cell(row, "country")
            code = country.upper() if len(country) == 2 else country_names.get(country.lower(), "")
            if code in need_consent:
                warns["legitimate-interest in a consent country"].append(f"line {number}: {email} ({country})")
        keep.append((number, row, failed))

    if data_rows == 0:
        return blocked(f"{path.name} has a header but no leads")

    unverified = []
    if not (args.suppress or args.no_suppress or "opt_out" in cols):
        unverified.append("do-not-contact not checked: give --suppress FILE, or --no-suppress if there is no such list")
    if ragged:
        unverified.append(f"{len(ragged)} rows have the wrong number of cells")
    if need_consent and "country" not in cols:
        unverified.append("--countries-need-consent given but there is no country column")

    print(f"lead list: {path.name}, {data_rows} leads")
    print("columns: " + ", ".join(f"{k}={v}" for k, v in sorted(cols.items())))
    print(f"lawful bases accepted: {', '.join(sorted(allowed))} (from {allowed_from})")
    if suppress_note:
        print(f"do-not-contact list: {suppress_note}")
    elif args.no_suppress:
        print("do-not-contact list: none (stated with --no-suppress)")
    if "opt_out" in cols:
        print(f"opt-out column: {cols['opt_out']}")
    if need_consent:
        print(f"consent countries: {len(need_consent)} (legitimate-interest there is listed for review)")
    print("Reference lists are unverified mstack conventions; this is not legal advice on email law.")

    total_fail_rows = len(bad_lines)
    unique = len(first_seen)
    print(f"unique valid emails: {unique}; rows failing a check: {total_fail_rows}")
    for label, items in fails.items():
        show(label, items, "FAIL")
    for label, items in warns.items():
        show(label, items, "WARN")
    show("rows with the wrong number of cells", ragged, "NOT VERIFIED")

    if clean:
        written = 0
        try:
            with clean.open("x", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(headers)
                for _number, row, failed in keep:
                    if not failed:
                        writer.writerow(row)
                        written += 1
        except FileExistsError:
            return blocked(f"--clean file {clean} already exists; give a new file name")
        print(f"clean copy: {clean} ({written} of {data_rows} leads; failing rows and repeat emails left out)")

    for note in unverified:
        print(f"NOT VERIFIED {note}")
    if total_fail_rows:
        parts = [f"{len(v)} {k}" for k, v in fails.items() if v]
        print(f"RESULT fail: {total_fail_rows} of {data_rows} leads fail ({', '.join(parts)})")
        return 1
    if unverified:
        print("RESULT not verified: " + "; ".join(unverified))
        return 2
    warn_count = sum(len(v) for v in warns.values())
    print(f"RESULT pass: {data_rows} leads, no failures" + (f", {warn_count} warnings to review" if warn_count else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
