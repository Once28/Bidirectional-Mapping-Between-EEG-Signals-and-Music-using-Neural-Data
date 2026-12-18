#!/usr/bin/env python3
"""Check on-pack claims (low fat, sugar free, natural, organic, recyclable) against a market rule table. Read-only.

  retail_claim_check.py products.csv                      rules from references/claim-rules.json
  retail_claim_check.py products.json --rules my-rules.json
  retail_claim_check.py products.csv --market EU-EXAMPLE  market for rows that do not name one
  retail_claim_check.py products.csv --out claims-report.json   writes a NEW file; refuses to overwrite

Products file: a CSV with one row per product, or JSON (a list of objects, or {"products": [...]}).
  sku       product id (also: id, gtin, item)
  market    the rule table's market key (or --market)
  form      solid or liquid; rules that differ by form need it
  claims    the claims printed on pack, separated by ";" or "|" (JSON: a list)
  materials packaging components as "bottle=PET;cap=PP;sleeve=PVC" (JSON: a dict or list)
  other fields named by the rules, for example fat_g, sugars_g, sat_fat_g (per 100 g or 100 ml as sold),
  organic_pct, artificial_additives (yes/no)

Rule table (JSON): {"markets": {"<market>": {"claims": {"<claim>": {"id": "...", "conditions": [
  {"field": "fat_g", "op": "<=", "value": "3", "form": "solid", "source": "...", "checked": "...", "verified": false}
]}}}}}. Ops: <=, <, >=, >, ==, !=, all_in (every listed material is in value), none_in.
A condition with "form" applies only to products of that form.

For each claim on each product it prints PASS, FAIL or NOT VERIFIED with the rule id, the field value and the limit.
  FAIL          a condition that applies to the product is broken by its data
  NOT VERIFIED  the market or claim has no rule, the product has no form where the rule needs one,
                or a field the rule needs is missing or unreadable
Rule values marked "verified": false are counted and named: they were not read in the primary source.

This checks the product's data against the rule table you give it. It is not legal or regulatory advice, and a
claim that passes here still needs sign-off by a qualified regulatory or legal reviewer for that market.

Exit codes: 0 = pass (every claim passes, or there were no claims), 1 = fail (at least one claim fails),
            2 = not verified (no fail, but a claim could not be checked) or blocked (no products file,
                unreadable file or rule table, no claims column). The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT_RULES = HERE.parent / "references" / "claim-rules.json"
ALIASES = {
    "sku": ["sku", "id", "product_id", "gtin", "item", "item_code"],
    "market": ["market", "country", "region"],
    "form": ["form", "physical_form", "state"],
    "claims": ["claims", "on_pack_claims", "claim", "pack_claims"],
    "materials": ["materials", "packaging", "packaging_materials", "pack_materials"],
}
OPS = {"<=", "<", ">=", ">", "==", "!=", "all_in", "none_in"}


def norm(text):
    return re.sub(r"[^a-z0-9%]+", " ", str(text).lower()).strip()


def key(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text).strip().lower()).strip("_")


def blocked(msg):
    print(f"blocked: {msg}")
    return 2


def split_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [p.strip() for p in re.split(r"[;|]", str(value)) if p.strip()]


def parse_materials(value):
    """Return [(component, material)] from "bottle=PET;cap=PP", a dict or a list."""
    if isinstance(value, dict):
        return [(str(k), str(v)) for k, v in value.items()]
    out = []
    for part in split_list(value):
        if "=" in part:
            comp, mat = part.split("=", 1)
            out.append((comp.strip(), mat.strip()))
        else:
            out.append((part, part))
    return out


def load_products(path):
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data.get("products") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ValueError("JSON needs a list of products or {\"products\": [...]}")
        return [{key(k): v for k, v in r.items()} for r in rows if isinstance(r, dict)]
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        return [{key(k): (v or "").strip() for k, v in r.items() if k is not None} for r in reader]


def pick(row, canon):
    for name in ALIASES[canon]:
        if name in row and row[name] not in (None, ""):
            return row[name]
    return None


def has_column(rows, canon):
    return any(name in r for r in rows for name in ALIASES[canon])


def number(value):
    s = str(value).strip().rstrip("%").replace(",", "")
    d = Decimal(s)
    if not d.is_finite():
        raise ValueError(f"{value!r} is not a finite number")
    return d


def check_condition(cond, product):
    """Return ("pass"|"fail"|"nv", detail)."""
    field, op, limit = cond.get("field"), cond.get("op"), cond.get("value")
    if op not in OPS or not field:
        return "nv", f"rule has an unknown op {op!r} or no field"
    if field == "materials":
        comps = product["materials"]
        if not comps:
            return "nv", "materials missing"
        if not isinstance(limit, list):
            return "nv", "rule value for materials is not a list"
        allowed = {norm(m) for m in limit}
        if op == "all_in":
            bad = [f"{c}={m}" for c, m in comps if norm(m) not in allowed]
        elif op == "none_in":
            bad = [f"{c}={m}" for c, m in comps if norm(m) in allowed]
        else:
            return "nv", f"op {op} does not apply to materials"
        shown = ";".join(f"{c}={m}" for c, m in comps)
        if bad:
            return "fail", f"materials {shown}: {', '.join(bad)} {'not in' if op == 'all_in' else 'in'} the list"
        return "pass", f"materials {shown} {'all in' if op == 'all_in' else 'none in'} the list"
    raw = product["row"].get(field)
    if raw is None or str(raw).strip() == "":
        return "nv", f"{field} missing"
    if op in ("==", "!="):
        same = norm(raw) == norm(limit)
        ok = same if op == "==" else not same
        return ("pass" if ok else "fail"), f"{field} {raw} (rule {op} {limit})"
    try:
        have, want = number(raw), number(limit)
    except (InvalidOperation, ValueError):
        return "nv", f"{field} {raw!r} is not a number"
    ok = {"<=": have <= want, "<": have < want, ">=": have >= want, ">": have > want}[op]
    return ("pass" if ok else "fail"), f"{field} {raw} (rule {op} {limit})"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("products", type=pathlib.Path, help="products CSV or JSON")
    ap.add_argument("--rules", type=pathlib.Path, default=DEFAULT_RULES, help="rule table JSON (default: the example)")
    ap.add_argument("--market", help="market for rows that do not name one")
    ap.add_argument("--out", type=pathlib.Path, help="write a JSON report to this NEW file")
    args = ap.parse_args()

    if args.out and args.out.exists():
        return blocked(f"{args.out} exists; give a new file name for --out")
    if not args.products.exists():
        return blocked(f"no products file at {args.products}")
    try:
        rules = json.loads(args.rules.read_text(encoding="utf-8"))
        markets = rules["markets"]
        if not isinstance(markets, dict):
            raise KeyError("markets")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return blocked(f"cannot read the rule table {args.rules}: {exc}")
    try:
        rows = load_products(args.products)
    except (OSError, ValueError, UnicodeDecodeError, csv.Error) as exc:
        return blocked(f"cannot read {args.products}: {exc}")
    if not rows:
        return blocked(f"no products in {args.products}")
    if not has_column(rows, "claims"):
        cols = sorted({k for r in rows for k in r})
        return blocked(f"no claims column; saw {', '.join(cols)}")

    print(f"checking {len(rows)} product(s) from {args.products.name} against {args.rules.name} "
          f"(markets: {', '.join(sorted(markets))})")
    fails, nvs, passes, report = [], [], [], []
    unverified_rules = set()
    claim_count = 0
    for i, row in enumerate(rows, 1):
        sku = pick(row, "sku") or f"row {i}"
        market = pick(row, "market") or args.market
        form = norm(pick(row, "form") or "")
        product = {"row": row, "materials": parse_materials(pick(row, "materials"))}
        for claim_text in split_list(pick(row, "claims")):
            claim_count += 1
            claim = norm(claim_text)
            entry = {"sku": sku, "market": market, "claim": claim_text}
            if not market:
                state, rid, details = "nv", "-", ["no market on the row and no --market"]
            elif market not in markets:
                state, rid, details = "nv", "-", [f"market {market} is not in the rule table"]
            else:
                table = {norm(k): v for k, v in markets[market].get("claims", {}).items()}
                rule = table.get(claim)
                if rule is None:
                    state, rid, details = "nv", "-", [f"no rule for '{claim}' in {market}"]
                else:
                    rid = rule.get("id", claim)
                    conds = rule.get("conditions", [])
                    needs_form = any(c.get("form") for c in conds)
                    if needs_form and not form:
                        state, details = "nv", ["form missing; the rule differs for solid and liquid"]
                    else:
                        apply = [c for c in conds if not c.get("form") or norm(c["form"]) == form]
                        if not apply:
                            state, details = "nv", [f"no condition for form '{form}'"]
                        else:
                            results = [check_condition(c, product) for c in apply]
                            for c in apply:
                                if not c.get("verified", False):
                                    unverified_rules.add(f"{rid}:{c.get('field')}{('/' + c['form']) if c.get('form') else ''}")
                            if any(s == "fail" for s, _ in results):
                                state = "fail"
                                details = [d for s, d in results if s == "fail"]
                            elif any(s == "nv" for s, _ in results):
                                state = "nv"
                                details = [d for s, d in results if s == "nv"]
                            else:
                                state, details = "pass", [d for _, d in results]
            line = f"{sku} [{market or '?'}] '{claim_text}' rule {rid}: {'; '.join(details)}"
            entry.update(state={"nv": "not verified"}.get(state, state), rule=rid, detail=details)
            report.append(entry)
            {"pass": passes, "fail": fails, "nv": nvs}[state].append(line)

    for line in passes:
        print(f"PASS {line}")
    for line in fails:
        print(f"FAIL {line}")
    for line in nvs:
        print(f"NOT VERIFIED {line}")
    if unverified_rules:
        print(f"note: {len(unverified_rules)} rule value(s) used are marked verified false (not read in the primary "
              f"source): {', '.join(sorted(unverified_rules))}")
    print("note: this is a data check against the rule table, not legal or regulatory advice; "
          "a qualified reviewer signs off claims for each market")
    print(f"checked {claim_count} claim(s) on {len(rows)} product(s): {len(passes)} pass, {len(fails)} fail, "
          f"{len(nvs)} not verified")
    if args.out:
        try:
            with open(args.out, "x", encoding="utf-8") as fh:
                json.dump({"rules": str(args.rules), "claims": report}, fh, indent=2)
            print(f"report written to {args.out}")
        except OSError as exc:
            return blocked(f"cannot write {args.out}: {exc}")
    if fails:
        extra = f", {len(nvs)} not verified" if nvs else ""
        print(f"RESULT fail: {len(fails)} claim(s) not supported by the data{extra}")
        return 1
    if nvs:
        print(f"RESULT not verified: {len(nvs)} claim(s) could not be checked")
        return 2
    if claim_count == 0:
        print("RESULT pass: no claims to check")
        return 0
    print(f"RESULT pass: {claim_count} claim(s) supported by the data under the rule table")
    return 0


if __name__ == "__main__":
    sys.exit(main())
