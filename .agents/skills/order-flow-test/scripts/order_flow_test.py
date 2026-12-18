#!/usr/bin/env python3
"""Run a scripted checkout, from cart to confirmation and refund, against a local or staging store and check
every response and the final order state. It places test orders on the store you name and changes nothing else.

  order_flow_test.py flow.json --base-url http://localhost:8000
  order_flow_test.py flow.json --base-url https://staging.shop.example.com --header "Authorization: {{env:STORE_TOKEN}}"
  order_flow_test.py flow.json --base-url http://localhost:8000 --dry-run        print the plan, send nothing
  order_flow_test.py flow.json --base-url http://localhost:8000 --out run.json   also write a new evidence file

The flow file (JSON) lists the calls in order:
  {"name": "guest checkout", "steps": [
    {"name": "create cart", "method": "POST", "path": "/cart", "body": {},
     "expect": {"status": 201, "exists": ["$.cart_id"]}, "capture": {"cart": "$.cart_id"}},
    {"name": "checkout", "method": "POST", "path": "/cart/{{cart}}/checkout", "body": {"card": "4242424242424242"},
     "expect": {"status": [200, 201], "equals": {"$.status": "paid"}, "money": {"$.subtotal": "48.48"},
                "sums": [{"parts": ["$.lines[*].line_total", "$.shipping", "$.tax"], "minus": ["$.discount"],
                          "equals": "$.total"}]},
     "capture": {"order": "$.order_id", "total": "$.total"}},
    {"name": "refund", "refund": true, "method": "POST", "path": "/orders/{{order}}/refunds", "body": {"amount": "{{total}}"},
     "expect": {"status": 201}},
    {"name": "final order", "final": true, "method": "GET", "path": "/orders/{{order}}",
     "expect": {"equals": {"$.status": "refunded"}, "money": {"$.refunded_total": "{{total}}"}}}]}

  expect.status   one code or a list of codes
  expect.exists   paths that are present and not null
  expect.equals   path -> exact JSON value
  expect.money    path -> amount, compared as decimals ("58.3" equals "58.30")
  expect.sums     the parts added (a [*] path adds every item), minus the minus paths, equal the equals path;
                  a missing optional part counts as 0 only when it is listed in "optional"
  capture         name -> path, used later as {{name}}; {{env:NAME}} reads an environment variable
  "final": true   marks the call that reads the final order state; "refund": true marks the refund call
Paths: $.a.b, $.lines[0].sku, $.lines[*].line_total.

Safety: the base URL is a loopback address, a .localhost or .test name, or a host with a label such as
staging, dev, test, qa, sandbox or preview (references/safety.json). Any other host is blocked unless it is
named with --allow-host; the top-level domain does not count (myshop.dev is blocked). Redirects are not
followed: a 3xx is reported as the call's status. A card-like number in a request that is not a known test card blocks the run.
Header values and request bodies are not printed.

Exit codes: 0 = pass, 1 = fail (a status, value, amount or sum that does not match, a response that is not JSON
            where a check needs JSON), 2 = not verified (calls skipped because an earlier value was not captured,
            no final-state call, no refund call, a dry run) or blocked (no flow, bad flow, host not allowed,
            a non-test card, a missing environment variable, store not reachable, --out exists).
The last line printed is the result.
"""
import argparse
import json
import os
import pathlib
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
SAFETY_FILE = HERE.parent / "references" / "safety.json"
TOKEN = re.compile(r"\{\{\s*([A-Za-z0-9_:.-]+)\s*\}\}")
CARDLIKE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


class Blocked(Exception):
    pass


class Missing(Exception):
    pass


def luhn(digits):
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def load_safety(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    return {k: data[k]["value"] for k in ("local_hosts", "local_suffixes", "test_labels", "test_cards")}


def host_allowed(url, safety, allow):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise Blocked(f"base URL {url!r} is not an http or https address")
    host = parts.hostname.lower()
    if host in [h.lower() for h in allow]:
        return host, "named with --allow-host"
    if host in safety["local_hosts"]:
        return host, "loopback"
    if any(host.endswith(s) for s in safety["local_suffixes"]):
        return host, "local or test name"
    labels = host.split(".")[:-1]  # the top-level domain is not a label: myshop.dev is not a test store
    for lab in labels:
        if lab in safety["test_labels"]:
            return host, f"test label '{lab}'"
    raise Blocked(f"host {host} does not look like a local or staging store; test orders there could reach a live "
                  f"store. If it is a test store, run again with --allow-host {host}")


def resolve(doc, path):
    """Return a list of values at path; [*] expands. Raises Missing."""
    if not path.startswith("$"):
        raise Missing(f"path {path!r} does not start with $")
    tokens = re.findall(r"\.([A-Za-z0-9_\-]+)|\[(\d+|\*)\]", path[1:])
    rebuilt = "".join(f".{a}" if a else f"[{b}]" for a, b in tokens)
    if rebuilt != path[1:]:
        raise Missing(f"path {path!r} is not understood")
    current = [doc]
    for key, idx in tokens:
        nxt = []
        for item in current:
            if key:
                if isinstance(item, dict) and key in item:
                    nxt.append(item[key])
                else:
                    raise Missing(f"{path} is missing")
            elif idx == "*":
                if not isinstance(item, list):
                    raise Missing(f"{path}: not a list")
                nxt.extend(item)
            else:
                if isinstance(item, list) and int(idx) < len(item):
                    nxt.append(item[int(idx)])
                else:
                    raise Missing(f"{path} is missing")
        current = nxt
    return current


def one(doc, path):
    vals = resolve(doc, path)
    if len(vals) != 1:
        raise Missing(f"{path} gives {len(vals)} values, expected one")
    return vals[0]


def dec(value, where):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{where} is {value!r}, not an amount")
    try:
        return Decimal(str(value).strip())
    except InvalidOperation:
        raise ValueError(f"{where} is {value!r}, not an amount")


def render(value, captured):
    """Replace {{name}} and {{env:NAME}}. A string that is only one token keeps the captured value's type."""
    if isinstance(value, dict):
        return {k: render(v, captured) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, captured) for v in value]
    if not isinstance(value, str):
        return value

    def lookup(name):
        if name.startswith("env:"):
            env = name[4:]
            if env not in os.environ:
                raise Blocked(f"environment variable {env} is not set")
            return os.environ[env]
        if name not in captured:
            raise Missing(f"{{{{{name}}}}} was not captured by an earlier call")
        return captured[name]

    whole = TOKEN.fullmatch(value.strip())
    if whole:
        return lookup(whole.group(1))
    return TOKEN.sub(lambda m: str(lookup(m.group(1))), value)


def card_numbers(obj, out):
    if isinstance(obj, dict):
        for v in obj.values():
            card_numbers(v, out)
    elif isinstance(obj, list):
        for v in obj:
            card_numbers(v, out)
    elif isinstance(obj, (str, int)) and not isinstance(obj, bool):
        for m in CARDLIKE.finditer(str(obj)):
            digits = re.sub(r"\D", "", m.group(0))
            if 13 <= len(digits) <= 19 and luhn(digits):
                out.append(digits)
    return out


def mask(digits):
    return f"{digits[:4]}...{digits[-4:]}"


def check_flow(flow):
    if not isinstance(flow, dict) or not isinstance(flow.get("steps"), list) or not flow["steps"]:
        raise Blocked("the flow file has no \"steps\" list")
    for i, st in enumerate(flow["steps"], 1):
        if not isinstance(st, dict):
            raise Blocked(f"step {i} is not an object")
        if str(st.get("method", "GET")).upper() not in METHODS:
            raise Blocked(f"step {i}: method {st.get('method')!r} is not one of {', '.join(sorted(METHODS))}")
        if not isinstance(st.get("path"), str) or not st["path"].startswith("/"):
            raise Blocked(f"step {i}: \"path\" must start with /")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is reported as its own status; it is never followed to a host that was not checked."""

    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def send(base, method, path, body, headers, timeout):
    url = base.rstrip("/") + path
    data = None
    hdrs = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    hdrs.update(headers)
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with OPENER.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def run_checks(st, status, raw, captured, label):
    """Return (fails, doc). Expected values in st were rendered before the call was sent."""
    fails = []
    expect = st.get("expect", {})
    want = expect.get("status")
    if want is not None:
        allowed = want if isinstance(want, list) else [want]
        if status not in allowed:
            fails.append(f"{label}: status {status}, expected {' or '.join(str(a) for a in allowed)}")
    needs_json = any(expect.get(k) for k in ("exists", "equals", "money", "sums")) or st.get("capture")
    doc = None
    if needs_json:
        try:
            doc = json.loads(raw.decode("utf-8") or "null")
        except (ValueError, UnicodeDecodeError):
            fails.append(f"{label}: the response is not JSON, so its fields cannot be checked")
            return fails, doc
    for path in expect.get("exists", []):
        try:
            if one(doc, path) is None:
                fails.append(f"{label}: {path} is null")
        except Missing as m:
            fails.append(f"{label}: {m}")
    for path, value in expect.get("equals", {}).items():
        try:
            got = one(doc, path)
            if got != value:
                fails.append(f"{label}: {path} is {json.dumps(got)}, expected {json.dumps(value)}")
        except Missing as m:
            fails.append(f"{label}: {m}")
    for path, value in expect.get("money", {}).items():
        try:
            got = dec(one(doc, path), path)
            want_amt = dec(value, f"expected {path}")
            if got != want_amt:
                fails.append(f"{label}: {path} is {got}, expected {want_amt}")
        except (Missing, ValueError) as m:
            fails.append(f"{label}: {m}")
    for rule in expect.get("sums", []):
        optional = set(rule.get("optional", []))
        try:
            total = Decimal("0")
            shown = []
            for sign, key in ((1, "parts"), (-1, "minus")):
                for path in rule.get(key, []):
                    try:
                        vals = resolve(doc, path)
                    except Missing:
                        if path in optional:
                            continue
                        raise
                    for v in vals:
                        total += sign * dec(v, path)
                    shown.append(("+ " if sign > 0 else "- ") + path)
            stated = dec(one(doc, rule["equals"]), rule["equals"])
            if stated != total:
                fails.append(f"{label}: {rule['equals']} is {stated}, expected {total} "
                             f"({' '.join(shown).lstrip('+ ')})")
        except (Missing, ValueError, KeyError) as m:
            fails.append(f"{label}: sum check could not be worked out: {m}")
    for name, path in st.get("capture", {}).items():
        try:
            captured[name] = one(doc, path)
        except Missing as m:
            fails.append(f"{label}: could not capture {name}: {m}")
    return fails, doc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("flow", type=pathlib.Path, help="the flow file (JSON)")
    ap.add_argument("--base-url", required=True, help="the local or staging store, e.g. http://localhost:8000")
    ap.add_argument("--allow-host", action="append", default=[], help="a host name you confirm is a test store")
    ap.add_argument("--header", action="append", default=[], help="'Name: value' sent on every call; value not printed")
    ap.add_argument("--timeout", type=float, default=10.0, help="seconds per call (default 10)")
    ap.add_argument("--safety", type=pathlib.Path, default=SAFETY_FILE, help="hosts and test cards file")
    ap.add_argument("--dry-run", action="store_true", help="print the calls and checks, send nothing")
    ap.add_argument("--out", type=pathlib.Path, help="write a NEW evidence file (refuses to overwrite)")
    args = ap.parse_args()

    try:
        if args.out and args.out.exists():
            raise Blocked(f"{args.out} already exists; name a new file for --out")
        if not args.flow.is_file():
            raise Blocked(f"flow file {args.flow} does not exist")
        try:
            flow = json.loads(args.flow.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise Blocked(f"flow file {args.flow} is not valid JSON ({exc})")
        check_flow(flow)
        safety = load_safety(args.safety)
        host, why = host_allowed(args.base_url, safety, args.allow_host)
        print(f"store: {args.base_url} (host {host}: {why})")
        if why == "named with --allow-host":
            print("note: this host was allowed by name; it is not checked to be a test store")
        headers = {}
        for h in args.header:
            if ":" not in h:
                raise Blocked(f"--header {h.split(':')[0]!r} needs the form 'Name: value'")
            name, value = h.split(":", 1)
            headers[name.strip()] = str(render(value.strip(), {}))
        print(f"note: test cards and host rules come from {args.safety.name}, unverified (checked 2026-12-10)")
    except Blocked as b:
        print(f"blocked: {b}")
        return 2

    steps = flow["steps"]
    print(f"flow: {flow.get('name', args.flow.name)}, {len(steps)} calls")
    has_final = any(st.get("final") for st in steps)
    has_refund = any(st.get("refund") or "refund" in (str(st.get("name", "")) + st["path"]).lower() for st in steps)

    captured, fails, unverified, log = {}, [], [], []
    for i, st in enumerate(steps, 1):
        method = str(st.get("method", "GET")).upper()
        label = f"step {i} ({st.get('name', method + ' ' + st['path'])})"
        try:
            path = render(st["path"], captured)
            body = render(st.get("body"), captured) if "body" in st else None
            st = dict(st, expect=render(st.get("expect", {}), captured))
            if body is not None or method in ("POST", "PUT", "PATCH"):
                cards = card_numbers(body, [])
                bad = [c for c in cards if c not in safety["test_cards"]]
                if bad:
                    raise Blocked(f"{label} sends card number {mask(bad[0])}, which is not in the test card list; "
                                  "use a published test card")
        except Missing as m:
            unverified.append(f"{label}: skipped, {m}")
            print(f"NOT VERIFIED {label}: skipped, {m}")
            log.append({"step": i, "name": st.get("name"), "skipped": str(m)})
            continue
        except Blocked as b:
            print(f"blocked: {b}")
            return 2
        checks = st.get("expect", {})
        if args.dry_run:
            print(f"plan {label}: {method} {path}; checks {', '.join(sorted(checks)) or 'none'}")
            continue
        try:
            status, raw = send(args.base_url, method, path, body, headers, args.timeout)
        except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            if i == 1:
                print(f"blocked: store not reachable at {args.base_url} ({reason}); start it or check the URL")
                return 2
            unverified.append(f"{label}: no answer ({reason})")
            print(f"NOT VERIFIED {label}: {method} {path} got no answer ({reason})")
            log.append({"step": i, "name": st.get("name"), "error": str(reason)})
            continue
        step_fails, _ = run_checks(st, status, raw, captured, label)
        fails.extend(step_fails)
        n = sum(len(checks.get(k, [])) for k in ("exists", "equals", "money", "sums")) + ("status" in checks)
        mark = "FAIL" if step_fails else "ok"
        print(f"{mark:4} {label}: {method} {path} -> {status}, {n} checks{', final state' if st.get('final') else ''}")
        for f in step_fails:
            print(f"     FAIL {f}")
        log.append({"step": i, "name": st.get("name"), "method": method, "path": path, "status": status,
                    "final": bool(st.get("final")), "fails": step_fails})

    if not has_final:
        unverified.append("no call is marked \"final\": true, so the final order state was not read")
    if not has_refund:
        unverified.append("the flow has no refund call, so refunds were not tested")
    for u in unverified[len([x for x in unverified if x.startswith('step')]):]:
        print(f"NOT VERIFIED {u}")

    if args.out and not args.dry_run:
        try:
            with open(args.out, "x", encoding="utf-8") as fh:
                json.dump({"base_url": args.base_url, "flow": flow.get("name"), "calls": log,
                           "fails": fails, "not_verified": unverified}, fh, indent=2)
            print(f"evidence written to {args.out}")
        except FileExistsError:
            print(f"blocked: {args.out} already exists")
            return 2

    print(f"checked {len(steps)} calls: {len(fails)} failed checks, {len(unverified)} not verified")
    if args.dry_run:
        print("RESULT not verified: dry run, nothing was sent")
        return 2
    if fails:
        print(f"RESULT fail: {len(fails)} check(s) failed; first: {fails[0]}")
        return 1
    if unverified:
        print(f"RESULT not verified: {unverified[0]}")
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
