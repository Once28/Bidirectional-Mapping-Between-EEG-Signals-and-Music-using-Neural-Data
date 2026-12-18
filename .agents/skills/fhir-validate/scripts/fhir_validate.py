#!/usr/bin/env python3
"""Check FHIR R4 JSON resources and bundles for structure, codes and references. Read-only, no network.

  fhir_validate.py patient.json                 one resource, or a Bundle
  fhir_validate.py export/                      every .json and .ndjson file in a folder (not recursive)
  fhir_validate.py bulk.ndjson                  one resource per line (a FHIR bulk export file)
  fhir_validate.py bundle.json --rules my-rules.json --strict-refs

What it checks, for every resource (bundle entries and contained resources included):
  structure   the file is JSON; each resource is an object with a resourceType; id, if present, has the
              FHIR id shape (letters, digits, '-' and '.', at most 64)
  required    the elements the rules file marks as required for that resourceType are present and not empty
              (choice elements such as medication[x] are met by any medicationX key)
  codes       status-like elements with a required binding hold an allowed code (Observation.status,
              Bundle.type, Patient.gender, ...); a code has no leading, trailing or double spaces
  systems     every Coding.system and Quantity.system is an absolute URI; common wrong spellings
              ("http://www.loinc.org", "SNOMED", an OID where FHIR uses a URL) fail with the right URL;
              codes in known systems (LOINC, SNOMED CT, ICD-10, ICD-10-CM, RxNorm, CVX, UCUM) have the
              right shape; a system not in the rules file is listed as a warning, its codes unchecked
  dates       birthDate is a FHIR date; *DateTime, recordedDate, authoredOn and issued are FHIR dateTimes
  references  each Reference.reference is "Type/id", an absolute URL, "urn:uuid:...", or "#id"; inside a
              Bundle every urn:uuid and every relative reference resolves to an entry (by fullUrl, or
              Type/id of an entry); "#id" resolves to a contained resource; fullUrls are unique
How unresolved relative references count: in document, message and collection bundles they fail; in
transaction, batch, searchset and history bundles the server may hold the target, so they are not verified
(--strict-refs makes them fail). A conditional reference ("Patient?identifier=...") in a transaction or batch
is resolved by the server, so it is not verified; its query is never printed. Absolute URLs that point outside the bundle are not verified: this script
makes no network calls. References in a resource that is not in a bundle are listed, not resolved.

A resourceType with no entry in the rules file is not verified for required elements (codes and references
are still checked). The rules are a small subset of FHIR R4 (4.0.1), written from memory and marked
unverified in references/fhir-r4-rules.json. This is not the official HL7 validator, does not check
profiles, cardinality maxima, invariants or terminology membership, and is not clinical advice.
Output names files, entry positions, Type/id, element paths and codes. It never prints names,
identifiers, addresses or date values, since those may be patient data.

Exit codes: 0 = pass, 1 = fail (a structural, required-element, code, system, date or reference problem),
            2 = not verified (a resourceType with no rules, a reference that could not be resolved here)
                or blocked (path missing, no .json or .ndjson files, an XML file, an unreadable rules file).
The last line printed is the result.
"""
import argparse
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "fhir-r4-rules.json"

ID_RE = re.compile(r"^[A-Za-z0-9\-.]{1,64}$")
REL_RE = re.compile(r"^([A-Z][A-Za-z]+)/([A-Za-z0-9\-.]{1,64})(/_history/[A-Za-z0-9\-.]{1,64})?$")
ABS_RE = re.compile(r"^https?://\S+$")
URI_RE = re.compile(r"^(https?://\S+|urn:(oid|uuid):\S+)$")
COND_RE = re.compile(r"^([A-Z][A-Za-z]+)\?\S+$")
UUID_RE = re.compile(r"^urn:uuid:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
CODE_RE = re.compile(r"^[^\s]+( [^\s]+)*$")
DATE_RE = re.compile(r"^[0-9]{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12][0-9]|3[01]))?)?$")
DATETIME_RE = re.compile(r"^[0-9]{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12][0-9]|3[01])"
                         r"(T([01][0-9]|2[0-3]):[0-5][0-9]:([0-5][0-9]|60)(\.[0-9]+)?(Z|[+-]((0[0-9]|1[0-3]):[0-5][0-9]|14:00)))?)?)?$")
DATETIME_KEYS = {"recordedDate", "authoredOn", "issued"}
OPEN_BUNDLES = {"transaction", "batch", "searchset", "history", "transaction-response", "batch-response"}
COND_BUNDLES = {"transaction", "batch"}


def shown(ref):
    """A reference as printed: a search query (it may carry an identifier) is cut to 'Type?...'."""
    return ref.split("?", 1)[0] + "?... (query not shown)" if "?" in ref else repr(ref)


class Report:
    def __init__(self):
        self.fails, self.unverified, self.warns, self.infos = [], [], [], []
        self.resources = 0
        self.types = {}


def value_of(entry):
    return entry.get("value") if isinstance(entry, dict) and "value" in entry else entry


def load_rules(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    rules = {
        "required": {k: value_of(v) for k, v in data.get("required", {}).items()},
        "value_sets": {k: value_of(v) for k, v in data.get("value_sets", {}).items()},
        "systems": {k: value_of(v) for k, v in data.get("code_systems", {}).items()},
        "aliases": {k: value_of(v) for k, v in data.get("system_aliases", {}).items()},
        "version": value_of(data.get("fhir_version", {})) or "unknown",
    }
    unverified = [k for sect in ("required", "value_sets", "code_systems", "system_aliases")
                  for k, v in data.get(sect, {}).items() if isinstance(v, dict) and v.get("verified") is False]
    return rules, len(unverified)


def empty(v):
    return v is None or v == "" or v == [] or v == {}


def check_coding(coding, path, where, rules, rep, seen_systems):
    if not isinstance(coding, dict):
        return
    system, code = coding.get("system"), coding.get("code")
    if code is not None:
        if not isinstance(code, str) or not CODE_RE.match(code):
            rep.fails.append(f"{where} {path}.code: not a valid FHIR code (leading, trailing or double spaces, or empty)")
    if system is None:
        if code is not None:
            rep.warns.append(f"{where} {path}: code {code!r} has no system, so its meaning is not fixed")
        return
    if not isinstance(system, str):
        rep.fails.append(f"{where} {path}.system: not a string")
        return
    if system in rules["aliases"]:
        rep.fails.append(f"{where} {path}.system: {system!r} is not the FHIR R4 system URL; use {rules['aliases'][system]!r}")
        return
    if not URI_RE.match(system):
        rep.fails.append(f"{where} {path}.system: {system!r} is not an absolute URI (http(s)://, urn:oid: or urn:uuid:)")
        return
    known = rules["systems"].get(system)
    if not known:
        seen_systems.add(system)
        return
    if isinstance(code, str) and known.get("pattern") and not re.match(known["pattern"], code):
        rep.fails.append(f"{where} {path}.code: {code!r} is not a well-formed {known.get('name', system)} code")


def check_dates(key, value, path, where, rep):
    if key == "birthDate" and isinstance(value, str):
        if not DATE_RE.match(value):
            rep.fails.append(f"{where} {path}: not a FHIR date (YYYY, YYYY-MM or YYYY-MM-DD); value not shown")
    elif (key.endswith("DateTime") or key in DATETIME_KEYS) and isinstance(value, str):
        if not DATETIME_RE.match(value):
            rep.fails.append(f"{where} {path}: not a FHIR dateTime (a time needs seconds and a zone); value not shown")


def walk(node, path, where, rules, rep, refs, seen_systems):
    """Visit every element below a resource; collect references, check codings and dates."""
    if isinstance(node, dict):
        if "coding" in node and isinstance(node["coding"], list):
            for i, c in enumerate(node["coding"]):
                check_coding(c, f"{path}.coding[{i}]", where, rules, rep, seen_systems)
        if "value" in node and "system" in node and isinstance(node.get("value"), (int, float)):
            check_coding({"system": node["system"], "code": node.get("code")}, path, where, rules, rep, seen_systems)
        if isinstance(node.get("reference"), str):
            refs.append((f"{path}.reference", node["reference"]))
        for k, v in node.items():
            if k in ("coding", "contained", "resource"):
                continue
            if k == "identifier":
                continue
            check_dates(k, v, f"{path}.{k}", where, rep)
            walk(v, f"{path}.{k}", where, rules, rep, refs, seen_systems)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk(v, f"{path}[{i}]", where, rules, rep, refs, seen_systems)


def check_resource(res, where, rules, rep, seen_systems, inner=False):
    """Check one resource and its contained resources; return its references as (path, ref, label).

    inner=True for a contained resource: its "#id" references are left for the container to resolve."""
    if not isinstance(res, dict):
        rep.fails.append(f"{where}: not a JSON object")
        return []
    rtype = res.get("resourceType")
    if not isinstance(rtype, str) or not rtype:
        rep.fails.append(f"{where}: no resourceType")
        return []
    rep.resources += 1
    rep.types[rtype] = rep.types.get(rtype, 0) + 1
    rid = res.get("id")
    label = f"{where} {rtype}/{rid}" if rid else f"{where} {rtype}"
    if rid is not None and (not isinstance(rid, str) or not ID_RE.match(rid)):
        rep.fails.append(f"{label}: id is not a FHIR id (letters, digits, '-' and '.', 1 to 64)")
    required = rules["required"].get(rtype)
    if required is None:
        rep.unverified.append(f"{label}: no rules for {rtype}, so its required elements were not checked")
    else:
        for el in required:
            if el.endswith("[x]"):
                stem = el[:-3]
                if not any(k.startswith(stem) and k[len(stem):][:1].isupper() and not empty(v) for k, v in res.items()):
                    rep.fails.append(f"{label}: required element {rtype}.{el} is missing")
            elif empty(res.get(el)):
                rep.fails.append(f"{label}: required element {rtype}.{el} is missing")
    for key, allowed in rules["value_sets"].items():
        t, el = key.split(".", 1)
        if t == rtype and el in res:
            v = res[el]
            if not isinstance(v, str) or v not in allowed:
                rep.fails.append(f"{label}: {key} is {v!r}; allowed: {', '.join(allowed)}")
    pairs = []
    walk(res, rtype, label, rules, rep, pairs, seen_systems)
    refs = [(p, ref, label) for p, ref in pairs]
    if inner:
        return refs
    contained_ids = set()
    for i, c in enumerate(res.get("contained") or []):
        if isinstance(c, dict) and c.get("id"):
            contained_ids.add(c["id"])
        refs += check_resource(c, f"{label} contained[{i}]", rules, rep, seen_systems, inner=True)
    out = []
    for p, ref, lab in refs:
        if ref.startswith("#"):
            if ref != "#" and ref[1:] not in contained_ids:
                rep.fails.append(f"{lab} {p}: {ref!r} does not match a contained resource")
            continue
        out.append((p, ref, lab))
    if rtype == "Bundle":
        check_bundle(res, label, rules, rep, seen_systems)
        return []
    return out


def check_bundle(bundle, label, rules, rep, seen_systems):
    btype = bundle.get("type")
    entries = bundle.get("entry") or []
    index, full_urls = set(), {}
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            rep.fails.append(f"{label} entry[{i}]: not a JSON object")
            continue
        fu = e.get("fullUrl")
        res = e.get("resource")
        if fu:
            if fu in full_urls:
                rep.fails.append(f"{label} entry[{i}]: fullUrl {fu!r} repeats entry[{full_urls[fu]}]")
            full_urls.setdefault(fu, i)
            index.add(fu)
            m = re.search(r"([A-Z][A-Za-z]+/[A-Za-z0-9\-.]{1,64})$", fu)
            if ABS_RE.match(fu) and m:
                index.add(m.group(1))
            if fu.startswith("urn:uuid:") and not UUID_RE.match(fu):
                rep.fails.append(f"{label} entry[{i}]: fullUrl {fu!r} is not a valid urn:uuid")
        if isinstance(res, dict) and res.get("resourceType") and res.get("id"):
            index.add(f"{res['resourceType']}/{res['id']}")
    open_bundle = btype in OPEN_BUNDLES
    for i, e in enumerate(entries):
        if not isinstance(e, dict) or "resource" not in e:
            continue
        refs = check_resource(e["resource"], f"{label} entry[{i}]", rules, rep, seen_systems)
        for p, ref, lab in refs:
            plain = re.sub(r"/_history/.*$", "", ref)
            m = REL_RE.match(ref)
            if ref.startswith("urn:uuid:"):
                if ref not in index:
                    rep.fails.append(f"{lab} {p}: {ref} does not resolve to any entry in the bundle")
            elif m:
                if plain not in index:
                    msg = f"{lab} {p}: {plain} does not resolve to any entry in the bundle"
                    if open_bundle and not rep.strict_refs:
                        rep.unverified.append(msg + f" (a {btype} bundle; the server may hold it)")
                    else:
                        rep.fails.append(msg)
            elif COND_RE.match(ref) and btype in COND_BUNDLES:
                rep.unverified.append(f"{lab} {p}: conditional reference {shown(ref)} is resolved by the server "
                                      f"when the {btype} is processed; not checked here")
            elif ABS_RE.match(ref):
                if plain not in index:
                    rep.unverified.append(f"{lab} {p}: {shown(ref)} points outside the bundle; not fetched")
            else:
                rep.fails.append(f"{lab} {p}: {shown(ref)} is not a valid reference (Type/id, URL, urn:uuid: or #id)")


def check_loose_refs(refs, rep):
    for p, ref, lab in refs:
        if ref.startswith("urn:uuid:") or REL_RE.match(ref) or ABS_RE.match(ref):
            rep.infos.append(f"{lab} {p}: {shown(ref) if '?' in ref else ref} not resolved (resource is not in a bundle)")
        else:
            rep.fails.append(f"{lab} {p}: {shown(ref)} is not a valid reference (Type/id, URL, urn:uuid: or #id)")


def collect(target):
    if target.is_dir():
        files = sorted(p for p in target.iterdir() if p.is_file() and p.suffix.lower() in (".json", ".ndjson"))
        xml = sorted(p for p in target.iterdir() if p.is_file() and p.suffix.lower() == ".xml")
        return files, xml
    if target.suffix.lower() == ".xml":
        return [], [target]
    return [target], []


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", type=pathlib.Path, help="a .json or .ndjson file, or a folder of them")
    ap.add_argument("--rules", type=pathlib.Path, default=RULES_FILE, help="rules file (default: references/fhir-r4-rules.json)")
    ap.add_argument("--strict-refs", action="store_true",
                    help="unresolved relative references fail in transaction, batch, searchset and history bundles too")
    args = ap.parse_args()

    if not args.path.exists():
        print(f"{args.path} does not exist")
        print(f"blocked: {args.path} does not exist; give a FHIR .json or .ndjson file or a folder of them")
        return 2
    try:
        rules, n_unverified = load_rules(args.rules)
    except (OSError, ValueError) as exc:
        print(f"cannot read rules file {args.rules}: {exc}")
        print("blocked: rules file unreadable")
        return 2
    files, xml = collect(args.path)
    if xml and not files:
        print(f"XML files seen: {', '.join(p.name for p in xml)}. This script reads FHIR JSON only.")
        print("blocked: FHIR XML is not read; export or convert the resources to JSON first")
        return 2
    if not files:
        print(f"no .json or .ndjson files in {args.path}")
        print("blocked: no FHIR JSON files found")
        return 2

    rep = Report()
    rep.strict_refs = args.strict_refs
    for x in xml:
        rep.unverified.append(f"{x.name}: FHIR XML is not read; give its JSON form to check it")
    seen_systems = set()
    print(f"Checking {len(files)} file(s) against FHIR R{rules['version']} rules in {args.rules.name} "
          f"({len(rules['required'])} resource types, {len(rules['value_sets'])} bound codes, {len(rules['systems'])} code systems).")
    if n_unverified:
        print(f"Note: {n_unverified} rule entries are marked unverified (written from memory, not re-read in the specification).")
    for f in files:
        docs = []
        try:
            text = f.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            rep.fails.append(f"{f.name}: cannot be read as UTF-8 text ({exc.__class__.__name__})")
            continue
        if f.suffix.lower() == ".ndjson":
            for n, line in enumerate(text.splitlines(), 1):
                if line.strip():
                    try:
                        docs.append((f"{f.name} line {n}", json.loads(line)))
                    except ValueError as exc:
                        rep.fails.append(f"{f.name} line {n}: not valid JSON ({exc.msg})")
        else:
            try:
                docs.append((f.name, json.loads(text)))
            except ValueError as exc:
                rep.fails.append(f"{f.name}: not valid JSON ({exc.msg}, line {exc.lineno})")
                continue
        for where, doc in docs:
            check_loose_refs(check_resource(doc, where, rules, rep, seen_systems), rep)

    types = ", ".join(f"{k} {v}" for k, v in sorted(rep.types.items())) or "none"
    print(f"Resources checked: {rep.resources} ({types})")
    for line in rep.fails:
        print(f"FAIL {line}")
    for line in rep.unverified:
        print(f"NOT VERIFIED {line}")
    for line in rep.warns:
        print(f"WARN {line}")
    for s in sorted(seen_systems):
        print(f"WARN code system {s} is not in the rules file; its codes were not checked for shape")
    for line in rep.infos:
        print(f"INFO {line}")
    print("Not checked: profiles, maximum cardinality, invariants, whether a code exists in its code system.")
    if rep.fails:
        print(f"RESULT fail: {len(rep.fails)} problem(s) in {rep.resources} resource(s)")
        return 1
    if rep.resources == 0:
        print("blocked: no FHIR resources found in the files")
        return 2
    if rep.unverified:
        print(f"RESULT not verified: {len(rep.unverified)} item(s) could not be checked here")
        return 2
    print(f"RESULT pass: {rep.resources} resource(s), no problems found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
