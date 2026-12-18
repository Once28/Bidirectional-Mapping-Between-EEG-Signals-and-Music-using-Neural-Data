#!/usr/bin/env python3
"""Replay signed sample payment events against a local webhook handler and check its answers and its state file.

  webhook_replay.py --url http://localhost:8765/webhook --secret-file test-secret.txt --state state.json
  webhook_replay.py --url http://127.0.0.1:4000/hooks --secret-env WEBHOOK_SECRET --scheme hex-body
  webhook_replay.py --url ... --secret-file s.txt --state state.json --out .mstack/webhook-replay.json

What it sends (event and object ids carry a run tag, so earlier runs in the same state file do not matter):
  valid         evt_1 payment.created then evt_2 payment.succeeded for pay_1, both correctly signed: expects 2xx
  bad signature evt_3 payment.refunded for pay_2 signed with a wrong secret, and the same with no signature
                header: expects 4xx for both, and pay_2 never refunded in the state
  duplicate     evt_2 sent again: expects 2xx (or 409), and evt_2 processed once in the state
  out of order  evt_5 payment.succeeded (sequence 2) for pay_3 before evt_4 payment.created (sequence 1):
                expects 2xx, and pay_3 still succeeded in the state
  old timestamp evt_6 payment.refunded for pay_4, correctly signed with a timestamp older than --tolerance:
                expects 4xx, and pay_4 never refunded. Only schemes that sign a timestamp can test this;
                for the others it is not verified.

Event body (JSON): {"id", "type", "created", "sequence", "data": {"object": {"id", "status", "amount", "currency"}}}.
Amounts are made-up test amounts written as decimal strings.

Schemes (references/replay-settings.json; generic shapes, check your provider's documentation):
  t-v1         header Webhook-Signature: t=<unix>,v1=<hex HMAC-SHA256 of "<t>.<body>">
  hex-body     header X-Signature: <hex HMAC-SHA256 of the body>
  base64-body  header X-Signature: <base64 HMAC-SHA256 of the body>
--header names another header.

State file (written by your handler, read here after the replay; never written by this script):
  {"objects": {"pay_..": "succeeded" or {"status": "succeeded", ...}},
   "processed": ["evt_..", ...] or {"evt_..": <times applied>}}
Without --state the state checks are not verified.

The secret comes from --secret-file or the environment variable --secret-env (default WEBHOOK_SECRET); it is
never printed. Use a test secret. Requests go only to --url, which has to be localhost, 127.0.0.1, [::1] or a
.localhost or .test name unless --allow-remote is given for a test host you named.

--out writes a JSON report to a NEW file and refuses to overwrite one.

Exit codes: 0 = pass, 1 = fail (a forged, stale or duplicate event applied or accepted, a stale event
            overwriting a newer one, a 5xx where a 2xx or 4xx was expected),
            2 = not verified (the valid event was refused, no state file, a check the scheme cannot do)
                or blocked (no secret, no handler answering, a URL that is not local, bad arguments).
The last line printed is the result.
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal

HERE = pathlib.Path(__file__).resolve().parent
SETTINGS = HERE.parent / "references" / "replay-settings.json"
LOCAL = {"localhost", "127.0.0.1", "::1"}


class Blocked(Exception):
    pass


def load_settings():
    data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    schemes = {k: v["value"] for k, v in data["schemes"].items()}
    return schemes, int(data["tolerance_seconds"]["value"])


def sign(scheme, secret, body, ts):
    key = secret.encode("utf-8")
    if scheme == "t-v1":
        mac = hmac.new(key, f"{ts}.".encode("utf-8") + body, hashlib.sha256).hexdigest()
        return f"t={ts},v1={mac}"
    raw = hmac.new(key, body, hashlib.sha256)
    return raw.hexdigest() if scheme == "hex-body" else base64.b64encode(raw.digest()).decode("ascii")


def event(tag, n, etype, obj, status, seq, created, amount="25.00"):
    return {"id": f"evt_{tag}_{n}", "type": etype, "created": created, "sequence": seq,
            "data": {"object": {"id": f"pay_{tag}_{obj}", "status": status,
                                "amount": str(Decimal(amount)), "currency": "USD"}}}


def send(url, body, headers, timeout):
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers=dict({"Content-Type": "application/json"}, **headers))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (urllib.error.URLError, OSError) as exc:
        raise Blocked(f"no handler answering at {url} ({getattr(exc, 'reason', exc)}); start it and run again")


def read_secret(args):
    if args.secret_file:
        p = pathlib.Path(args.secret_file)
        if not p.is_file():
            raise Blocked(f"secret file {p} not found")
        secret = p.read_text(encoding="utf-8").strip()
    else:
        secret = os.environ.get(args.secret_env, "").strip()
        if not secret:
            raise Blocked(f"no secret: set the environment variable {args.secret_env} or pass --secret-file "
                          "with the handler's test webhook secret")
    if not secret:
        raise Blocked("the secret is empty")
    return secret


def check_url(url, allow_remote):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise Blocked(f"--url {url!r} is not an http(s) URL")
    host = parts.hostname.lower()
    local = host in LOCAL or host.endswith(".localhost") or host.endswith(".test")
    if not local and not allow_remote:
        raise Blocked(f"{host} is not a local host; nothing was sent. Pass --allow-remote only for a test "
                      "environment you named")
    return host


def read_state(path):
    """Return (objects, processed) or raise ValueError with the reason."""
    p = pathlib.Path(path)
    if not p.is_file():
        raise ValueError(f"state file {p} not found after the replay")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"state file {p} is not valid JSON ({exc})")
    if not isinstance(data, dict) or not isinstance(data.get("objects"), dict):
        raise ValueError(f"state file {p} has no 'objects' map")
    objects = {}
    for k, v in data["objects"].items():
        objects[k] = v.get("status") if isinstance(v, dict) else v
    proc = data.get("processed")
    if isinstance(proc, list):
        counts = {}
        for e in proc:
            counts[e] = counts.get(e, 0) + 1
        proc = counts
    elif not isinstance(proc, dict):
        proc = None
    return objects, proc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=False, help="the local webhook handler URL to POST to")
    ap.add_argument("--secret-file", help="file holding the handler's test webhook secret")
    ap.add_argument("--secret-env", default="WEBHOOK_SECRET", help="environment variable with the secret")
    ap.add_argument("--scheme", default="t-v1", help="t-v1 (default), hex-body or base64-body")
    ap.add_argument("--header", help="signature header name, if not the scheme's default")
    ap.add_argument("--state", help="JSON state file your handler writes (read only)")
    ap.add_argument("--tolerance", type=int, help="seconds a signed timestamp may be old (default from references)")
    ap.add_argument("--settle", type=float, default=0.3, help="seconds to wait before reading the state file")
    ap.add_argument("--timeout", type=float, default=5.0, help="seconds per request")
    ap.add_argument("--run-tag", help="tag in event and object ids (default: from the clock)")
    ap.add_argument("--allow-remote", action="store_true", help="allow a non-local test host you named")
    ap.add_argument("--out", help="write a JSON report to this NEW file")
    args = ap.parse_args()

    try:
        schemes, default_tol = load_settings()
        if not args.url:
            raise Blocked("no --url: give the local URL of the webhook handler")
        if args.scheme not in schemes:
            raise Blocked(f"unknown scheme {args.scheme!r}; known: {', '.join(sorted(schemes))}")
        tol = default_tol if args.tolerance is None else args.tolerance
        if tol <= 0:
            raise Blocked("--tolerance has to be a positive number of seconds")
        if args.out and pathlib.Path(args.out).exists():
            raise Blocked(f"{args.out} exists; refusing to overwrite. Pick a new file")
        host = check_url(args.url, args.allow_remote)
        secret = read_secret(args)
    except Blocked as exc:
        print(f"blocked: {exc}")
        return 2

    scheme = schemes[args.scheme]
    header = args.header or scheme["header"]
    tag = args.run_tag or f"r{int(time.time())}"
    now = int(time.time())
    print(f"webhook-replay: {args.url} (host {host}), scheme {args.scheme}, header {header}, run tag {tag}")
    print(f"tolerance {tol} s (settings unverified: check your provider's documentation)")

    results = []  # (check, state, detail)

    def post(ev, ts=None, key=secret, with_header=True):
        body = json.dumps(ev, separators=(",", ":")).encode("utf-8")
        hdrs = {header: sign(args.scheme, key, body, now if ts is None else ts)} if with_header else {}
        code = send(args.url, body, hdrs, args.timeout)
        print(f"  sent {ev['id']} {ev['type']} {ev['data']['object']['id']}"
              f"{'' if with_header else ' (no signature)'} -> {code}")
        return code

    ok2 = lambda c: 200 <= c < 300
    rej = lambda c: 400 <= c < 500

    e1 = event(tag, 1, "payment.created", 1, "created", 1, now - 120)
    e2 = event(tag, 2, "payment.succeeded", 1, "succeeded", 2, now - 100)
    e3 = event(tag, 3, "payment.refunded", 2, "refunded", 2, now - 90)
    e4 = event(tag, 4, "payment.created", 3, "created", 1, now - 80)
    e5 = event(tag, 5, "payment.succeeded", 3, "succeeded", 2, now - 50)
    e6 = event(tag, 6, "payment.refunded", 4, "refunded", 2, now - tol - 600)

    try:
        print("valid:")
        c1, c2 = post(e1), post(e2)
        if not (ok2(c1) and ok2(c2)):
            print(f"NOT VERIFIED valid: the correctly signed events got {c1} and {c2}, not 2xx. Check the secret, "
                  "--scheme, --header and that the handler reads this event shape; nothing else can be judged")
            print(f"RESULT not verified: the handler refused the valid signed event ({c1}, {c2})")
            return 2
        results.append(("valid", "pass", f"correctly signed events accepted ({c1}, {c2})"))

        print("bad signature:")
        c3 = post(e3, key=secret + "-wrong")
        c3b = post(e3, with_header=False)
        for label, c in (("wrong signature", c3), ("missing signature", c3b)):
            if rej(c):
                results.append(("bad signature", "pass", f"{label} rejected ({c})"))
            elif ok2(c):
                results.append(("bad signature", "fail", f"{label} on {e3['id']} accepted with {c}; expected 4xx"))
            else:
                results.append(("bad signature", "fail", f"{label} on {e3['id']} answered {c}; expected 4xx "
                                "(a 5xx makes the provider retry a forged event)"))

        print("duplicate:")
        c2d = post(e2)
        if ok2(c2d) or c2d == 409:
            results.append(("duplicate", "pass", f"redelivered {e2['id']} acknowledged ({c2d})"))
        else:
            results.append(("duplicate", "fail", f"redelivered {e2['id']} answered {c2d}; expected 2xx or 409, "
                            "so the provider keeps retrying it"))

        print("out of order:")
        c5, c4 = post(e5), post(e4)
        if ok2(c5) and ok2(c4):
            results.append(("out of order", "pass", f"both events acknowledged ({c5}, {c4})"))
        else:
            results.append(("out of order", "fail", f"answered {c5} and {c4}; expected 2xx for both"))

        print("old timestamp:")
        if scheme["signed_timestamp"]:
            c6 = post(e6, ts=now - tol - 600)
            if rej(c6):
                results.append(("old timestamp", "pass", f"event signed {tol + 600} s ago rejected ({c6})"))
            else:
                results.append(("old timestamp", "fail", f"{e6['id']} signed {tol + 600} s ago answered {c6}; "
                                f"expected 4xx (tolerance {tol} s)"))
        else:
            print("  skipped: this scheme signs no timestamp")
            results.append(("old timestamp", "not verified",
                            f"scheme {args.scheme} signs no timestamp, so a replayed old event cannot be told apart"))
    except Blocked as exc:
        print(f"blocked: {exc}")
        return 2

    if args.state:
        time.sleep(max(args.settle, 0))
        try:
            objects, processed = read_state(args.state)
        except ValueError as exc:
            results.append(("state", "not verified", str(exc)))
        else:
            p = lambda n: f"pay_{tag}_{n}"
            st = objects.get(p(1))
            results.append(("state valid", "pass" if st == "succeeded" else "fail",
                            f"{p(1)} is {st!r}; expected 'succeeded'"))
            st = objects.get(p(2))
            results.append(("state bad signature", "fail" if st == "refunded" else "pass",
                            f"{p(2)} is {st!r}" + ("; the forged refund was applied" if st == "refunded" else "")))
            st = objects.get(p(3))
            results.append(("state out of order", "pass" if st == "succeeded" else "fail",
                            f"{p(3)} is {st!r}; expected 'succeeded' (the older payment.created arrived last)"))
            if scheme["signed_timestamp"]:
                st = objects.get(p(4))
                results.append(("state old timestamp", "fail" if st == "refunded" else "pass",
                                f"{p(4)} is {st!r}" + ("; the stale refund was applied" if st == "refunded" else "")))
            if processed is None:
                results.append(("state duplicate", "not verified", "state file has no 'processed' list or map"))
            else:
                n = processed.get(e2["id"], 0)
                results.append(("state duplicate", "pass" if n == 1 else "fail",
                                f"{e2['id']} processed {n} time(s); expected 1"))
    else:
        results.append(("state", "not verified", "no --state file given, so what the handler applied is unknown"))

    print("checks:")
    for check, state, detail in results:
        print(f"{state.upper():13} {check}: {detail}")

    fails = [r for r in results if r[1] == "fail"]
    nvs = [r for r in results if r[1] == "not verified"]
    passes = len(results) - len(fails) - len(nvs)
    print(f"{passes} passed, {len(fails)} failed, {len(nvs)} not verified")

    if args.out:
        out = pathlib.Path(args.out)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            with open(out, "x", encoding="utf-8") as fh:
                json.dump({"url": args.url, "scheme": args.scheme, "run_tag": tag,
                           "checks": [{"check": c, "state": s, "detail": d} for c, s, d in results]}, fh, indent=2)
            print(f"report written to {out}")
        except FileExistsError:
            print(f"blocked: {out} appeared during the run; refusing to overwrite")
            return 2

    if fails:
        print("RESULT fail: " + "; ".join(f"{c}: {d}" for c, _, d in fails))
        return 1
    if nvs:
        print("RESULT not verified: " + "; ".join(f"{c}: {d}" for c, _, d in nvs))
        return 2
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
