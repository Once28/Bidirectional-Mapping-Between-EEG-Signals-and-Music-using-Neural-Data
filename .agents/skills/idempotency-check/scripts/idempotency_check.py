#!/usr/bin/env python3
"""Check that payment endpoints give the same result for a repeated idempotency key. Reads only.

  idempotency_check.py log capture.har                    a HAR saved from browser dev tools or a proxy
  idempotency_check.py log payments.jsonl                 a JSON list, {"entries": [...]}, or one JSON object per line
  idempotency_check.py replay pairs.json --url http://localhost:4242
                                                          sends each request twice with one key, then once more with
                                                          a changed body, to a local test server you started
  idempotency_check.py log capture.har --require-key --out .mstack/idempotency-report.json

What it checks, per idempotency key:
  same key, same request     the later answers have the same status and body as the settled first answer
                             (fields in --ignore left out); two different charge ids for one key is a duplicate charge
  same key, other request    the server refuses it (400, 409 or 422); a 2xx answer means the key did not protect it
  retries                    a different answer after a first 409/429/5xx is a warning, not a failure
  payment POSTs with no key  listed as a warning; a failure with --require-key
A log record needs: method, url or path, the key (a header or an idempotency_key field), the request body,
the status and the response body. HAR entries have all of these when the content was saved.

Log record fields (JSON): method, url|path, headers (dict or list of {name, value}), idempotency_key|key,
request_body|body, status|status_code, response_body|response. Nested {"request": {...}, "response": {...}}
works too. Amounts are compared as decimals.

Replay file (JSON): a list, or {"requests": [...]}, each {"name", "method", "path", "body", "headers"?, "key"?,
"changed_body"?}. Keys get a fresh run suffix unless --keep-keys, so an old cached answer is not compared.
Without changed_body the script adds 1 to the body's amount field; with neither, that check is not verified.
Replay sends only to the --url you give, and only to localhost, 127.0.0.1, [::1], *.localhost or *.test unless
the host is named with --allow-host. It creates real records on that server: use test keys and a test database.

The default header names, payment paths, ignored fields and status lists are in references/idempotency.json
(unverified defaults). This is a behaviour check, not a PCI DSS or card-network compliance assessment.

Exit codes: 0 = pass, 1 = fail (duplicate charge, different result, changed request accepted, missing key with
            --require-key), 2 = not verified (no key sent twice, an answer missing from the log, a timeout)
                or blocked (no file, unreadable format, server not reachable, host not allowed, --out exists).
The last line printed is the result.
"""
import argparse
import json
import pathlib
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation

HERE = pathlib.Path(__file__).resolve().parent
DEFAULTS_FILE = HERE.parent / "references" / "idempotency.json"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def load_defaults():
    data = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))
    return {k: v["value"] for k, v in data.items() if isinstance(v, dict) and "value" in v}


def blocked(msg):
    print(f"blocked: {msg}")
    return 2


# ---------- reading ----------

def canon(text):
    """A request or response body as a comparable value: parsed JSON, or stripped text."""
    if text is None:
        return None
    if isinstance(text, (dict, list)):
        return text
    s = str(text).strip()
    if s == "":
        return ""
    try:
        return json.loads(s)
    except ValueError:
        return s


def header_map(headers):
    out = {}
    if isinstance(headers, dict):
        for k, v in headers.items():
            out[str(k).lower()] = str(v)
    elif isinstance(headers, list):
        for h in headers:
            if isinstance(h, dict) and "name" in h:
                out[str(h["name"]).lower()] = str(h.get("value", ""))
    return out


def first(d, *names):
    for n in names:
        if isinstance(d, dict) and n in d and d[n] is not None:
            return d[n]
    return None


def path_of(url):
    if not url:
        return ""
    p = urllib.parse.urlsplit(str(url))
    return p.path or str(url)


def to_status(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def record(n, method, url, headers, key_field, req_body, status, resp_body, key_headers):
    hm = header_map(headers)
    key = key_field
    if key is None:
        for h in key_headers:
            if h.lower() in hm:
                key = hm[h.lower()]
                break
    return {"n": n, "method": str(method or "").upper(), "path": path_of(url), "key": key,
            "req": canon(req_body), "status": to_status(status), "resp": canon(resp_body)}


def read_log(path, key_headers):
    text = path.read_text(encoding="utf-8", errors="replace")
    fmt = "JSON"
    try:
        data = json.loads(text)
    except ValueError:
        data = []
        for i, line in enumerate(text.splitlines(), 1):
            if line.strip():
                try:
                    data.append(json.loads(line))
                except ValueError:
                    raise ValueError(f"line {i} is not JSON")
        fmt = "JSON lines"
    recs = []
    if isinstance(data, dict) and isinstance(data.get("log"), dict):
        fmt = "HAR"
        for i, e in enumerate(data["log"].get("entries", []), 1):
            rq, rs = e.get("request", {}), e.get("response", {})
            body = (rq.get("postData") or {}).get("text")
            content = (rs.get("content") or {}).get("text")
            status = rs.get("status")
            if status in (0, None):
                status = None
            recs.append(record(i, rq.get("method"), rq.get("url"), rq.get("headers"), None, body, status, content,
                               key_headers))
        return fmt, recs
    if isinstance(data, dict):
        data = first(data, "entries", "requests", "records", "events")
    if not isinstance(data, list):
        raise ValueError("expected a HAR, a JSON list, {\"entries\": [...]} or JSON lines")
    for i, e in enumerate(data, 1):
        if not isinstance(e, dict):
            raise ValueError(f"record {i} is not an object")
        rq = e.get("request") if isinstance(e.get("request"), dict) else e
        rs = e.get("response") if isinstance(e.get("response"), dict) else e
        resp_body = first(rs, "response_body", "body") if rs is not e else first(e, "response_body", "response")
        recs.append(record(i, first(rq, "method"), first(rq, "url", "path", "endpoint"), first(rq, "headers"),
                           first(rq, "idempotency_key", "key") or first(e, "idempotency_key"),
                           first(rq, "request_body", "body") if rq is not e else first(e, "request_body", "body"),
                           first(rs, "status", "status_code", "response_status"), resp_body, key_headers))
    return fmt, recs


# ---------- comparing ----------

def strip(value, ignore):
    if isinstance(value, dict):
        return {k: strip(v, ignore) for k, v in value.items() if k not in ignore}
    if isinstance(value, list):
        return [strip(v, ignore) for v in value]
    return value


def flat(value, prefix=""):
    out = {}
    if isinstance(value, dict):
        for k, v in value.items():
            out.update(flat(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            out.update(flat(v, f"{prefix}[{i}]"))
    else:
        out[prefix or "(body)"] = value
    return out


def same_value(a, b):
    try:
        return Decimal(str(a)) == Decimal(str(b)) and not isinstance(a, bool) and not isinstance(b, bool)
    except (InvalidOperation, ValueError):
        return a == b


def diffs(a, b):
    fa, fb = flat(a), flat(b)
    out = []
    for k in sorted(set(fa) | set(fb)):
        if k not in fa or k not in fb or not same_value(fa[k], fb[k]):
            out.append(f"{k} {show(fa.get(k))} -> {show(fb.get(k))}")
    return out


def show(v):
    if v is None:
        return "(none)"
    if isinstance(v, float):
        return str(Decimal(str(v)))
    return str(v) if not isinstance(v, str) else v


def field(body, name):
    return body.get(name) if isinstance(body, dict) else None


def ok2(status):
    return status is not None and 200 <= status < 300


def analyse(recs, opt):
    """Return (fails, warns, notver, oks, repeated_keys)."""
    fails, warns, notver, oks = [], [], [], []
    groups = {}
    for r in recs:
        if r["key"]:
            groups.setdefault(r["key"], []).append(r)
        elif r["method"] == "POST" and any(p in r["path"] for p in opt.paths):
            msg = f"{r['method']} {r['path']} (request {r['n']}): no idempotency key"
            (fails if opt.require_key else warns).append(msg)
    repeated = {k: g for k, g in groups.items() if len(g) > 1}
    for key, g in repeated.items():
        bad = []
        base = g[0]
        settled = None
        same = []
        for r in g:
            other = (r["method"], r["path"]) != (base["method"], base["path"]) or bool(diffs(base["req"], r["req"]))
            if r["status"] is None or r["resp"] is None:
                missing = r.get("err") or f"has no saved {'status' if r['status'] is None else 'response body'}"
                notver.append(f"{key}: request {r['n']} {missing}")
                bad.append("nv")
                continue
            if other:
                change = "; ".join(diffs(base["req"], r["req"])[:4]) if base["path"] == r["path"] \
                    else f"path {base['path']} -> {r['path']}"
                if ok2(r["status"]):
                    fails.append(f"{key}: reused with a different request ({change}) and accepted with {r['status']}; "
                                 f"expected {', '.join(map(str, opt.reject))} (requests {base['n']}, {r['n']})")
                    bad.append("f")
                elif r["status"] in opt.reject:
                    oks.append(f"{key}: different request ({change}) refused with {r['status']} as expected")
                else:
                    warns.append(f"{key}: different request answered {r['status']}; expected "
                                 f"{', '.join(map(str, opt.reject))} (request {r['n']})")
                continue
            same.append(str(r["n"]))
            if settled is None:
                if r is not base and base["status"] in opt.retryable:
                    warns.append(f"{key}: retried after {base['status']}; request {r['n']} answered {r['status']}")
                if r["status"] in opt.retryable and r is not g[-1]:
                    continue
                settled = r
                continue
            if r["status"] in opt.retryable and r["status"] != settled["status"]:
                warns.append(f"{key}: request {r['n']} answered {r['status']} after a settled {settled['status']}")
                continue
            a, b = strip(settled["resp"], opt.ignore), strip(r["resp"], opt.ignore)
            ida, idb = field(settled["resp"], opt.id_field), field(r["resp"], opt.id_field)
            if ok2(settled["status"]) and ok2(r["status"]) and ida is not None and idb is not None and ida != idb:
                amt = field(settled["resp"], opt.amount_field)
                amt2 = field(r["resp"], opt.amount_field)
                amount = f"; amount {show(amt)} and {show(amt2)}" if amt is not None else ""
                fails.append(f"{key}: duplicate charge: {r['method']} {r['path']} answered {settled['status']} with "
                             f"{opt.id_field} {ida} then {r['status']} with {opt.id_field} {idb}{amount} "
                             f"(requests {settled['n']}, {r['n']})")
                bad.append("f")
            elif settled["status"] != r["status"] or diffs(a, b):
                what = [f"status {settled['status']} -> {r['status']}"] if settled["status"] != r["status"] else []
                what += diffs(a, b)[:4]
                fails.append(f"{key}: different result for the same request: {'; '.join(what)} "
                             f"(requests {settled['n']}, {r['n']})")
                bad.append("f")
        if settled is not None and settled["status"] in opt.retryable and not bad:
            notver.append(f"{key}: every answer was {settled['status']} or another retry status, so no settled "
                          f"result to compare (requests {', '.join(same)})")
            bad.append("nv")
        if not bad and len(same) > 1:
            oks.append(f"{key}: {len(same)} requests ({', '.join(same)}), same result")
    return fails, warns, notver, oks, repeated


# ---------- replay ----------

def host_allowed(url, allow):
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not host:
        return False, "the --url needs http:// or https:// and a host"
    if host in LOCAL_HOSTS or host.endswith(".localhost") or host.endswith(".test") or host in allow:
        return True, host
    return False, (f"{host} is not a local test host; replay sends real requests, so name the host with "
                   f"--allow-host {host} only if it is your own test environment")


def send(url, method, body, headers, timeout):
    data = None
    h = {str(k): str(v) for k, v in (headers or {}).items()}
    if body is not None:
        data = (json.dumps(body) if isinstance(body, (dict, list)) else str(body)).encode()
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def bump(body, name):
    if not isinstance(body, dict) or name not in body:
        return None
    v = body[name]
    try:
        d = Decimal(str(v)) + 1
    except (InvalidOperation, ValueError):
        return None
    out = dict(body)
    out[name] = int(d) if isinstance(v, int) else (str(d) if isinstance(v, str) else float(d))
    return out


def replay(args, opt):
    good, why = host_allowed(args.url, set(h.lower() for h in args.allow_host))
    if not good:
        return None, why
    try:
        data = json.loads(args.input.read_text(encoding="utf-8"))
    except ValueError as e:
        return None, f"{args.input} is not JSON ({e})"
    if isinstance(data, dict):
        data = data.get("requests")
    if not isinstance(data, list) or not data:
        return None, f"{args.input} has no requests; expected a list or {{\"requests\": [...]}}"
    run = secrets.token_hex(4)
    recs, notes, n = [], [], 0
    base_url = args.url.rstrip("/")
    for i, p in enumerate(data, 1):
        if not isinstance(p, dict) or "path" not in p:
            return None, f"request {i} in {args.input} has no path"
        key = str(p.get("key") or f"mstack-idem-{i}")
        if not args.keep_keys:
            key = f"{key}-{run}"
        method = str(p.get("method", "POST")).upper()
        headers = {k: v for k, v in dict(p.get("headers") or {}).items()
                   if str(k).lower() != args.send_header.lower()}
        headers[args.send_header] = key
        body = p.get("body")
        changed = p.get("changed_body") if "changed_body" in p else bump(body, opt.amount_field)
        plan = [body, body]
        if not args.no_mismatch:
            if changed is None:
                notes.append(f"{p.get('name', key)}: no changed_body and no {opt.amount_field} field; "
                             f"reused key with a different body was not tested")
            else:
                plan.append(changed)
        for b in plan:
            n += 1
            err = None
            try:
                status, text = send(base_url + p["path"], method, b, headers, args.timeout)
            except urllib.error.URLError as e:
                reason = getattr(e, "reason", e)
                if "timed out" in str(reason).lower():
                    status, text, err = None, None, f"timed out after {args.timeout}s"
                else:
                    return None, f"server not reachable at {args.url} ({reason}); start the test server and run again"
            except (TimeoutError, OSError) as e:
                status, text, err = None, None, f"failed ({e})"
            recs.append({"n": n, "method": method, "path": p["path"], "key": key, "req": canon(b),
                         "status": status, "resp": canon(text), "err": err})
    return (recs, notes, run), None


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["log", "replay"], help="log: read a HAR or JSON log; replay: send requests to --url")
    ap.add_argument("input", type=pathlib.Path, help="the HAR or JSON log (log), or the requests file (replay)")
    ap.add_argument("--url", help="replay: base URL of your local test server, e.g. http://localhost:4242")
    ap.add_argument("--allow-host", action="append", default=[], help="replay: also allow this exact host (repeatable)")
    ap.add_argument("--timeout", type=float, default=10.0, help="replay: seconds per request (default 10)")
    ap.add_argument("--keep-keys", action="store_true", help="replay: send keys exactly as written, no run suffix")
    ap.add_argument("--no-mismatch", action="store_true", help="replay: skip the reused-key-with-different-body request")
    ap.add_argument("--send-header", default="Idempotency-Key", help="replay: header that carries the key")
    ap.add_argument("--key-header", action="append", default=[], help="log: another header name that carries the key")
    ap.add_argument("--path", action="append", default=[], help="another path part that marks a payment request")
    ap.add_argument("--ignore", action="append", default=[], help="another response field to leave out of the comparison")
    ap.add_argument("--id-field", default="id", help="response field with the charge or payment id (default id)")
    ap.add_argument("--amount-field", default="amount", help="field with the amount (default amount)")
    ap.add_argument("--require-key", action="store_true", help="a payment POST with no key fails instead of warning")
    ap.add_argument("--out", type=pathlib.Path, help="also write the findings as JSON to this NEW file")
    args = ap.parse_args()

    if args.out and args.out.exists():
        return blocked(f"{args.out} exists; pick a new file name (it is never overwritten)")
    if not args.input.exists():
        return blocked(f"{args.input} does not exist")
    if not args.input.is_file():
        return blocked(f"{args.input} is not a file")
    d = load_defaults()

    class Opt:
        pass
    opt = Opt()
    opt.paths = d["payment_paths"] + args.path
    opt.ignore = set(d["ignore_fields"] + args.ignore)
    opt.retryable = set(d["retryable_status"])
    opt.reject = sorted(set(d["reject_status"]))
    opt.id_field, opt.amount_field, opt.require_key = args.id_field, args.amount_field, args.require_key
    key_headers = [h.lower() for h in d["key_headers"] + args.key_header]

    notes = []
    if args.mode == "log":
        if args.url:
            return blocked("--url is for replay mode; log mode reads the file only")
        try:
            fmt, recs = read_log(args.input, key_headers)
        except (ValueError, UnicodeDecodeError) as e:
            return blocked(f"cannot read {args.input}: {e}")
        if not recs:
            return blocked(f"{args.input} holds no requests")
        print(f"idempotency-check: log {args.input.name} ({fmt}, {len(recs)} requests)")
    else:
        if not args.url:
            return blocked("replay needs --url with your local test server, e.g. --url http://localhost:4242")
        got, why = replay(args, opt)
        if got is None:
            return blocked(why)
        recs, notes, run = got
        print(f"idempotency-check: replay {args.input.name} to {args.url} ({len(recs)} requests sent, run {run})")

    fails, warns, notver, oks, repeated = analyse(recs, opt)
    notver += notes
    print(f"checked: {len(repeated)} keys sent more than once; same key + same request -> same status and body "
          f"(ignoring {', '.join(sorted(opt.ignore))}); same key + different request -> refused "
          f"({', '.join(map(str, opt.reject))}); payment POSTs carry a key ({'required' if opt.require_key else 'warning'})")
    for line in oks:
        print(f"ok   {line}")
    for line in fails:
        print(f"FAIL {line}")
    for line in warns:
        print(f"WARN {line}")
    for line in notver:
        print(f"NOT VERIFIED {line}")
    print("note: header names, payment paths, ignored fields and status lists come from references/idempotency.json; "
          "they are unverified defaults")
    print("note: not checked: two requests with one key at the same moment (concurrency), or keys that expire")

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with open(args.out, "x", encoding="utf-8") as fh:
            json.dump({"mode": args.mode, "input": str(args.input), "fail": fails, "warn": warns,
                       "not_verified": notver, "ok": oks}, fh, indent=2)
        print(f"wrote {args.out}")

    if fails:
        keys = sorted({f.split(":")[0] for f in fails})
        print(f"RESULT fail: {len(fails)} problem(s): {', '.join(keys)}")
        return 1
    if notver:
        print(f"RESULT not verified: {len(notver)} item(s) could not be checked")
        return 2
    if not repeated:
        print("RESULT not verified: no idempotency key was sent more than once, so there is nothing to compare")
        return 2
    print(f"RESULT pass: {len(repeated)} keys give the same result on repeat" + (f"; {len(warns)} warning(s)" if warns else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
