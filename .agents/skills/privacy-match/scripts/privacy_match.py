#!/usr/bin/env python3
"""Compare a privacy policy with what the app's source code really does. Read-only.

  privacy_match.py POLICY SOURCE_DIR
  privacy_match.py privacy.md src/ --first-party api.myapp.example --exclude 'tests/*'
  privacy_match.py privacy.html . --vendors my-vendors.json --out .mstack/privacy-match.json

POLICY is a .md, .txt or .html file (export a PDF or Word file to text first). SOURCE_DIR is scanned for
code files (.js .ts .jsx .tsx .vue .svelte .html .py .rb .go .swift .kt .java .dart .php and more) and
dependency files (package.json, requirements.txt, pyproject.toml, Gemfile, go.mod, Podfile,
AndroidManifest.xml). node_modules, .git, dist, build, .next, vendor, venv and similar folders are skipped.

What it finds in the code:
  vendors     SDK imports and dependency names, public keys (G-..., phc_..., pk_test_...) and hosts of the
              services in references/vendors.json (Sentry, PostHog, Stripe, ...)
  hosts       every other https:// or wss:// host the code calls or loads (links in href= are ignored);
              hosts given with --first-party (and their subdomains) are the app's own and are not checked
  data        form fields (<input>, <select>, <textarea> by name, id, type, autocomplete) and device or
              request APIs (geolocation, camera, contacts, client IP) mapped to the categories in
              references/data-fields.json (email address, phone number, precise location, ...)
What it checks in the policy:
  named       each vendor, host and data category found is named in the policy (vendor name, host, its
              domain, or one of the category's words) in a sentence that does not deny it
  contradicts a policy sentence that says the app does not collect, track or use something ("we do not
              collect your location", "no analytics", "we do not share data with third parties") while
              the code shows it; the sentence and the code line are both printed

Only the patterns in the two reference files are looked for. A vendor or field not in them is not found:
add entries, or pass your own files with --vendors and --fields (same format, merged on top).
This compares two texts. It does not check the policy against any law (GDPR, CCPA or other); it is not
legal advice, and a qualified person signs off the policy.

Exit codes: 0 = pass (everything found is named, nothing contradicted),
            1 = fail (something found is not named, or the policy denies something the code does),
            2 = not verified (files it could not read: minified, too large, not text)
                or blocked (no policy, empty policy, no source files, a bad option, --out exists).
The last line printed is the result.
"""
import argparse
import fnmatch
import html
import json
import os
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
REFS = HERE.parent / "references"

CODE_EXT = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte", ".astro", ".html", ".htm", ".php",
            ".py", ".rb", ".go", ".swift", ".kt", ".java", ".dart", ".erb", ".hbs", ".ejs"}
MANIFESTS = {"package.json", "requirements.txt", "pyproject.toml", "pipfile", "gemfile", "go.mod", "podfile",
             "package.swift", "build.gradle", "build.gradle.kts", "androidmanifest.xml", "pubspec.yaml"}
SKIP_DIRS = {"node_modules", ".git", "dist", "build", ".next", "out", "vendor", "venv", ".venv", "__pycache__",
             ".mstack", "coverage", "Pods", ".turbo", ".cache", "target", ".svelte-kit", ".nuxt"}
IGNORE_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "www.w3.org", "w3.org", "schema.org", "json-schema.org",
                "xmlns.com", "purl.org"}
MAX_BYTES = 1_000_000

IMPORT_LINE = re.compile(r"^\s*(import\b|from\s+\S+\s+import\b|export\s+.*\bfrom\b|.*\brequire\s*\(|.*\bimport\s*\(|"
                         r"<script\b|@import\b|gem\s|require\s)")
URL = re.compile(r"\b(?:https?|wss?)://([A-Za-z0-9.-]+\.[A-Za-z]{2,}|localhost)(?::\d+)?", re.I)
HREF = re.compile(r"\bhref\s*=\s*[\"'{]?\s*[\"'`]?\s*$", re.I)
FORM_TAG = re.compile(r"<(input|select|textarea)\b([^>]*)>", re.I | re.S)
ATTR = re.compile(r"\b(name|id|type|autocomplete|autoComplete)\s*=\s*\{?\s*[\"'`]([^\"'`]+)[\"'`]", re.I)
COMMENT = re.compile(r"^\s*(//|#(?!!)|\*|/\*|<!--)")
NEG_COLLECT = re.compile(
    r"\b(do not|don't|does not|doesn't|never|will not|won't|not|no longer|without)\b.{0,80}?"
    r"\b(collect|collects|collected|collecting|gather|gathers|store|stores|track|tracks|tracking|record|records|"
    r"ask for|request|access|accesses|log|logs|receive|receives)\b"
    r"|\bno\b.{0,60}\b(is|are)\s+(collected|stored|tracked|recorded|logged)\b|\bcollects? no\b", re.I)
NEG_USE = re.compile(
    r"\b(do not|don't|does not|doesn't|never|will not|won't|not)\b.{0,60}?\b(use|uses|using|embed|load|include|"
    r"send|share|shares)\b|\bno\s+(third[- ]party|third parties|analytics|tracking|trackers|cookies|advertising|"
    r"ads|crash reporting|error reporting)\b", re.I)
THIRD = ["third party", "third-party", "third parties", "other companies", "outside services"]
# A denial scoped to children ("we do not knowingly collect personal information from children under 13") or
# written as a condition ("if you do not want us to collect your location, ...") says nothing about what the
# app does for its users, so it is not held against the code.
CHILD_SCOPE = re.compile(r"\b(children|child|kids|minors|under (the age of )?1[3-8]|younger than 1[3-8])\b", re.I)
CONDITION = re.compile(r"\b(if|unless|should|when|where)\s+(you|users?|they|a user)\s*$", re.I)


def blocked(msg):
    print(f"blocked: {msg}")
    return 2


def load_ref(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def unwrap(entry):
    return entry.get("value", entry) if isinstance(entry, dict) else entry


def term_re(term):
    left = r"(?<![A-Za-z0-9])" if term[:1].isalnum() else ""
    right = r"s?(?![A-Za-z0-9])" if term[-1:].isalnum() else ""
    return re.compile(left + re.escape(term) + right, re.I)


def has_term(text, terms):
    return next((t for t in terms if t and term_re(t).search(text)), None)


def read_policy(path):
    suffix = path.suffix.lower()
    if suffix in (".pdf", ".docx", ".doc", ".rtf", ".pages"):
        raise ValueError(f"{suffix} is not read; export the policy to .md, .txt or .html first")
    text = path.read_text(encoding="utf-8")
    if suffix in (".html", ".htm"):
        text = re.sub(r"<(script|style)\b.*?</\1>", " ", text, flags=re.I | re.S)
        text = re.sub(r"<br\s*/?>|</(p|li|h[1-6]|div|tr)>", "\n", text, flags=re.I)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    sentences = []
    for line in text.splitlines():
        line = re.sub(r"^[\s>#*\-+\d.)]+", "", line).strip()
        for part in re.split(r"(?<=[.!?])\s+", line):
            if part.strip():
                sentences.append(part.strip())
    return sentences


def registrable(host):
    parts = host.lower().split(".")
    if len(parts) >= 3 and len(parts[-2]) <= 3 and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def host_matches(host, domain):
    host, domain = host.lower(), domain.lower()
    return host == domain or host.endswith("." + domain)


def word_match(line, pattern):
    """A bare word like 'stripe' only on import or dependency lines; anything with punctuation on any line."""
    left = r"(?<![\w-])" if pattern[:1].isalnum() else ""
    right = r"(?![\w-])" if pattern[-1:].isalnum() else ""
    return re.search(left + re.escape(pattern) + right, line) is not None


def walk(root, excludes, policy_path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            path = pathlib.Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            if policy_path and path.resolve() == policy_path:
                continue
            if any(fnmatch.fnmatch(rel, pat) for pat in excludes):
                continue
            lower = name.lower()
            is_manifest = lower in MANIFESTS or fnmatch.fnmatch(lower, "requirements*.txt")
            if is_manifest or path.suffix.lower() in CODE_EXT:
                yield path, rel, is_manifest


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("policy", help="the privacy policy: .md, .txt or .html")
    p.add_argument("source", help="the app's source folder")
    p.add_argument("--first-party", action="append", default=[], metavar="HOST",
                   help="a host the app itself runs (its subdomains too); repeatable")
    p.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                   help="a path under SOURCE_DIR to skip, e.g. 'tests/*'; repeatable")
    p.add_argument("--vendors", help="extra vendors file in the format of references/vendors.json")
    p.add_argument("--fields", help="extra data categories file in the format of references/data-fields.json")
    p.add_argument("--out", help="also write the findings as JSON to this NEW file (refuses to overwrite)")
    args = p.parse_args()

    policy = pathlib.Path(args.policy)
    src = pathlib.Path(args.source)
    if not policy.is_file():
        return blocked(f"policy {policy} does not exist or is not a file")
    if not src.is_dir():
        return blocked(f"source folder {src} does not exist or is not a folder")
    if args.out and pathlib.Path(args.out).exists():
        return blocked(f"--out {args.out} exists; pick a new file name")
    try:
        sentences = read_policy(policy)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return blocked(f"cannot read the policy {policy}: {exc}")
    words = sum(len(s.split()) for s in sentences)
    if words < 20:
        return blocked(f"the policy {policy} has {words} words; that is not a policy to compare")

    try:
        vref = load_ref(REFS / "vendors.json")
        fref = load_ref(REFS / "data-fields.json")
        vendors = {k: unwrap(v) for k, v in vref.get("vendors", {}).items()}
        kinds = unwrap(vref.get("kinds", {}))
        cats = {k: unwrap(v) for k, v in fref.get("categories", {}).items()}
        any_terms = unwrap(fref.get("any", [])) or []
        if args.vendors:
            extra = load_ref(args.vendors)
            vendors.update({k: unwrap(v) for k, v in extra.get("vendors", extra).items() if k not in ("about", "kinds")})
            kinds.update(unwrap(extra.get("kinds", {})))
        if args.fields:
            extra = load_ref(args.fields)
            cats.update({k: unwrap(v) for k, v in extra.get("categories", extra).items() if k not in ("about", "any")})
        key_res = {name: [re.compile(k) for k in v.get("keys", [])] for name, v in vendors.items()}
        form_res = {c: re.compile(v["form"], re.I) for c, v in cats.items() if v.get("form")}
        code_res = {c: re.compile(v["code"], re.I) for c, v in cats.items() if v.get("code")}
    except (OSError, ValueError, KeyError, AttributeError, TypeError, re.error) as exc:
        return blocked(f"cannot read the reference files: {exc}")

    first_party = [h.strip().lower() for h in args.first_party if h.strip()]
    found_vendors, found_hosts, found_cats = {}, {}, {}
    skipped, scanned = [], 0

    def note(store, key, where, what):
        flat = " ".join(what.split())[:110]
        store.setdefault(key, []).append(f"{where}: {flat}")

    for path, rel, is_manifest in walk(src, args.exclude, policy.resolve()):
        try:
            size = path.stat().st_size
            raw = path.read_bytes()
        except OSError as exc:
            skipped.append(f"{rel}: cannot read ({exc.strerror})")
            continue
        if size > MAX_BYTES:
            skipped.append(f"{rel}: {size} bytes, over the {MAX_BYTES} byte limit; check it by hand or --exclude it")
            continue
        if b"\x00" in raw[:4096]:
            skipped.append(f"{rel}: not a text file")
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            skipped.append(f"{rel}: not UTF-8 text")
            continue
        lines = text.splitlines()
        if path.name.endswith(".min.js") or (lines and len(text) / len(lines) > 500):
            skipped.append(f"{rel}: minified or bundled, so its calls cannot be read line by line")
            continue
        scanned += 1
        for n, line in enumerate(lines, 1):
            if COMMENT.match(line):
                continue
            where = f"{rel}:{n}"
            import_like = is_manifest or IMPORT_LINE.match(line)
            for name, v in vendors.items():
                for pat in v.get("imports", []):
                    bare = re.fullmatch(r"[A-Za-z0-9_]+", pat) is not None
                    if (import_like or not bare) and word_match(line, pat):
                        note(found_vendors, name, where, line)
                        break
                else:
                    for kre in key_res[name]:
                        if kre.search(line):
                            note(found_vendors, name, where, line)
                            break
            for m in URL.finditer(line):
                host = m.group(1).lower().rstrip(".")
                if HREF.search(line[:m.start()]) or host in IGNORE_HOSTS or host.endswith(".local"):
                    continue
                if any(host_matches(host, fp) for fp in first_party):
                    continue
                owner = next((nm for nm, v in vendors.items() if any(host_matches(host, d) for d in v.get("hosts", []))), None)
                if owner:
                    note(found_vendors, owner, where, line)
                else:
                    note(found_hosts, host, where, line)
            for c, cre in code_res.items():
                if cre.search(line):
                    note(found_cats, c, where, line)
        for m in FORM_TAG.finditer(text):
            attrs = {a.lower(): v for a, v in ATTR.findall(m.group(2))}
            if attrs.get("type", "").lower() in ("hidden", "submit", "button", "checkbox", "radio"):
                continue
            n = text.count("\n", 0, m.start()) + 1
            for c, fre in form_res.items():
                if any(fre.search(v) for k, v in attrs.items() if k != "type") or fre.search(attrs.get("type", "")):
                    note(found_cats, c, f"{rel}:{n}", m.group(0).replace("\n", " "))

    if scanned == 0 and not skipped:
        return blocked(f"no code or dependency files found under {src}")

    def denials(regex):
        """(sentence, denied part): from the negation to the sentence end, or just the X of 'no X'."""
        out = []
        for s in sentences:
            if CHILD_SCOPE.search(s):
                continue
            for m in regex.finditer(s):
                if CONDITION.search(s[:m.start()]):
                    continue
                out.append((s, m.group(0) if m.group(0).lower().startswith("no ") else s[m.start():]))
        return out

    neg_collect = denials(NEG_COLLECT)
    neg_use = denials(NEG_USE)
    negative = {s for s, _ in neg_collect + neg_use}
    kept = []
    for s in sentences:
        for sent, part in neg_collect + neg_use:
            if sent == s:
                s = s.replace(part, " ")
        kept.append(s)
    positive = " \n ".join(kept)

    fails, unverified, info, ok = [], [], [], []
    report = {"policy": str(policy), "source": str(src), "files_scanned": scanned, "items": []}

    def contradiction(terms, pools):
        for pool in pools:
            for s, part in pool:
                t = has_term(part, terms)
                if t:
                    return s, t
        return None

    for name, where in sorted(found_vendors.items()):
        v = vendors[name]
        kind = v.get("kind", "")
        names = list(v.get("names", [])) + [name] + list(v.get("hosts", []))
        hit = contradiction(names + kinds.get(kind, []) + THIRD, [neg_use]) or contradiction(kinds.get(kind, []), [neg_collect])
        item = {"type": "vendor", "name": name, "kind": kind, "found_at": where[:5], "uses": len(where)}
        if hit:
            fails.append(f"contradicted: the policy says \"{hit[0]}\" but the code uses {name} ({kind}) at {where[0]}")
            item["status"] = "contradicted"
        elif has_term(positive, names):
            ok.append(f"vendor {name} ({kind}): named; found at {where[0]}" + (f" and {len(where) - 1} more" if len(where) > 1 else ""))
            item["status"] = "named"
        else:
            fails.append(f"not named: vendor {name} ({kind}) is used at {where[0]}" +
                         (f" and {len(where) - 1} more" if len(where) > 1 else "") + " but the policy does not name it")
            item["status"] = "not named"
        report["items"].append(item)

    for host, where in sorted(found_hosts.items()):
        reg = registrable(host)
        label = reg.split(".")[0]
        names = [host, reg] + ([label] if len(label) > 3 else [])
        hit = contradiction(THIRD + names, [neg_use])
        item = {"type": "host", "name": host, "found_at": where[:5], "uses": len(where)}
        if hit:
            fails.append(f"contradicted: the policy says \"{hit[0]}\" but the code calls {host} at {where[0]}")
            item["status"] = "contradicted"
        elif has_term(positive, names):
            ok.append(f"host {host}: named; found at {where[0]}")
            item["status"] = "named"
        else:
            fails.append(f"not named: third-party host {host} is called at {where[0]}" +
                         (f" and {len(where) - 1} more" if len(where) > 1 else "") +
                         " but the policy names neither it nor " + reg + " (if the app runs it, pass --first-party " + reg + ")")
            item["status"] = "not named"
        report["items"].append(item)

    for cat, where in sorted(found_cats.items()):
        terms = cats[cat].get("policy", [])
        hit = contradiction(terms + any_terms, [neg_collect])
        item = {"type": "data", "name": cat, "found_at": where[:5], "uses": len(where)}
        if hit:
            fails.append(f"contradicted: the policy says \"{hit[0]}\" but the code collects {cat} at {where[0]}")
            item["status"] = "contradicted"
        elif has_term(positive, terms):
            ok.append(f"data {cat}: named; found at {where[0]}")
            item["status"] = "named"
        else:
            fails.append(f"not named: {cat} is collected at {where[0]}" +
                         (f" and {len(where) - 1} more" if len(where) > 1 else "") + " but the policy does not mention it")
            item["status"] = "not named"
        report["items"].append(item)

    for s in skipped:
        unverified.append(s)
    if not (found_vendors or found_hosts or found_cats):
        info.append("nothing in the reference lists was found in the code; only those patterns are looked for")

    print(f"privacy match: policy {policy} ({len(sentences)} sentences, {len(negative)} that deny something)")
    print(f"source: {src}, {scanned} files scanned, {len(skipped)} skipped; first party: {', '.join(first_party) or 'none given'}")
    print(f"found: {len(found_vendors)} vendors, {len(found_hosts)} other hosts, {len(found_cats)} data categories")
    print("reference lists: references/vendors.json and references/data-fields.json (checked 2026-12-10, unverified "
          "examples)" + (f" + {args.vendors}" if args.vendors else "") + (f" + {args.fields}" if args.fields else ""))
    for x in ok:
        print(f"  ok   {x}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: this compares the policy text with the code; it does not check the policy against any law and is "
          "not legal advice")

    report.update(fails=fails, not_verified=unverified)
    if args.out:
        out = pathlib.Path(args.out)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            with open(out, "x", encoding="utf-8") as fh:
                json.dump(report, fh, indent=2)
            print(f"wrote {out}")
        except FileExistsError:
            return blocked(f"--out {out} exists; pick a new file name")
        except OSError as exc:
            return blocked(f"cannot write {out}: {exc}")

    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} file(s) not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} file(s) could not be read; what they do is not compared")
        return 2
    total = len(found_vendors) + len(found_hosts) + len(found_cats)
    print(f"RESULT pass: {total} item(s) found in {scanned} files, each named in the policy, none contradicted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
