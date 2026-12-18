#!/usr/bin/env python3
"""Check a HAR capture of a page load for tracking before consent and after reject. Read-only.

  consent_check.py capture.har --choice reject
  consent_check.py capture.har --choice accept --signal cookie:cmp_state
  consent_check.py capture.har --choice none                  page loaded, banner not answered
  consent_check.py capture.har --choice reject --signal-time 2026-12-10T10:00:03Z
  consent_check.py capture.har --choice accept --hosts my-hosts.json --out findings.json

--choice says which button was clicked in the capture: accept, reject, or none (no click).

What it checks:
  before consent   every request to a host on the tracking list (references/tracking-hosts.json, or --hosts)
                   that started before the consent signal. Categories set to "fail" (analytics, advertising)
                   fail; "warn" categories (tag-manager) warn. With --choice none, every request counts.
  tracking cookies a tracking cookie (_ga, _fbp ...) sent or set before the consent signal, or set after reject
  after reject     with --choice reject, every request to a "fail" category host after the signal
  recorded state   the consent cookie or request (references/consent-signals.json, or --signal) records the
                   same choice as --choice
  consent mode     the Google 'gcs' parameter on requests after the signal matches the choice
                   (granted after accept, denied after reject)
Third-party hosts not on the list are printed so the list can be extended; they are not judged.

The consent signal is the first cookie or request from the signals file (or --signal cookie:NAME or
url:REGEX) that records the clicked choice. A cookie first seen in a request header was set some time
before that request; requests between the last request without it and the first with it cannot be placed
and are reported as not verified. --signal-time gives the click time and skips the search.

--allow-denied-pings turns requests that carry gcs=G100 (Google consent mode, all denied) from fail into
warn, for teams that decided such pings are acceptable. The default counts them.

This reports what the capture sent and when, against the user's own tracker list. It does not decide what
is lawful and is not legal advice.

Exit codes: 0 = pass, 1 = fail (a tracker before consent or after reject, a tracking cookie, a recorded
            state or consent mode value that does not match the choice), 2 = not verified (no consent
            signal found, a state that cannot be read, requests that cannot be placed in time) or blocked
            (no --choice, missing or unreadable HAR, no requests). The last line printed is the result.
"""
import argparse
import datetime
import json
import pathlib
import re
import sys
import urllib.parse

HERE = pathlib.Path(__file__).resolve().parent
REFS = HERE.parent / "references"


def blocked(msg):
    print(f"blocked: {msg}")
    return 2


def parse_time(text):
    s = str(text or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        t = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    return t


def headers(block, name):
    return [h.get("value", "") for h in (block or {}).get("headers", []) if str(h.get("name", "")).lower() == name]


def request_cookies(entry):
    """name -> value of cookies the request sent."""
    req = entry.get("request", {})
    found = {}
    for c in req.get("cookies", []) or []:
        if c.get("name"):
            found[c["name"]] = str(c.get("value", ""))
    for line in headers(req, "cookie"):
        for part in line.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                found.setdefault(k.strip(), v.strip())
    return found


def response_cookies(entry):
    """name -> value of cookies the response set."""
    resp = entry.get("response", {})
    found = {}
    for c in resp.get("cookies", []) or []:
        if c.get("name"):
            found[c["name"]] = str(c.get("value", ""))
    for line in headers(resp, "set-cookie"):
        for one in line.split("\n"):
            first = one.split(";", 1)[0]
            if "=" in first:
                k, v = first.split("=", 1)
                found.setdefault(k.strip(), v.strip())
    return found


def host_of(url):
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def match_host(url, value):
    """value is host or host/path-prefix; host matches itself and subdomains."""
    host_part, _, path_part = value.partition("/")
    host = host_of(url)
    if not (host == host_part or host.endswith("." + host_part)):
        return False
    if path_part:
        return urllib.parse.urlsplit(url).path.lstrip("/").startswith(path_part)
    return True


def site_of(host):
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def gcs_of(entry):
    req = entry.get("request", {})
    url = req.get("url", "")
    vals = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("gcs", [])
    body = ((req.get("postData") or {}).get("text") or "")
    vals += re.findall(r"(?:^|[&?\s])gcs=(G1[01-][01-])", body)
    return vals[0] if vals else None


def state_from(text, sig):
    acc, rej = sig.get("accept"), sig.get("reject")
    if rej and re.search(rej, text, re.I):
        return "reject"
    if acc and re.search(acc, text, re.I):
        return "accept"
    return "unknown"


def load_json(path, what):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, f"{what} {path} does not exist"
    except (ValueError, OSError) as exc:
        return None, f"{what} {path} is not readable JSON ({exc})"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("har", type=pathlib.Path, help="the HAR file of one page load")
    ap.add_argument("--choice", choices=["accept", "reject", "none"], help="the button clicked in the capture")
    ap.add_argument("--hosts", type=pathlib.Path, default=REFS / "tracking-hosts.json", help="tracker list JSON")
    ap.add_argument("--signals", type=pathlib.Path, default=REFS / "consent-signals.json", help="consent signals JSON")
    ap.add_argument("--signal", action="append", default=[], help="cookie:NAME or url:REGEX; replaces the signals file")
    ap.add_argument("--signal-time", help="time of the click (ISO 8601); skips the signal search for timing")
    ap.add_argument("--allow-denied-pings", action="store_true", help="gcs=G100 requests warn instead of fail")
    ap.add_argument("--out", type=pathlib.Path, help="write findings to this NEW JSON file")
    args = ap.parse_args()

    if not args.choice:
        return blocked("say which button was clicked in this capture: --choice accept, reject or none")
    if args.out and args.out.exists():
        return blocked(f"{args.out} exists; this script never overwrites a file, pick a new name")
    if not args.har.exists():
        return blocked(f"{args.har} does not exist")
    har, err = load_json(args.har, "HAR")
    if err:
        return blocked(err)
    entries = (har.get("log") or {}).get("entries") if isinstance(har, dict) else None
    if not isinstance(entries, list):
        return blocked(f"{args.har.name} has no log.entries; is it a HAR export?")
    if not entries:
        return blocked(f"{args.har.name} has no requests in it; record the page load again with the network panel open")
    if not all(isinstance(e, dict) and isinstance(e.get("request", {}), dict)
           and isinstance(e.get("response", {}), dict) for e in entries):
        return blocked(f"{args.har.name}: log.entries holds items that are not HAR entries; export the HAR again")
    cfg, err = load_json(args.hosts, "tracker list")
    if err:
        return blocked(err)
    try:
        policy = {k: (v.get("value") if isinstance(v, dict) else v) for k, v in cfg.get("categories", {}).items()}
        hosts = [(h["value"], h.get("category", "analytics")) for h in cfg.get("hosts", [])]
        tcookies = [(c["value"], c.get("match", "exact")) for c in cfg.get("cookies", [])]
    except (AttributeError, KeyError, TypeError):
        return blocked(f"tracker list {args.hosts} is not in the expected shape (see references/tracking-hosts.json)")
    if not hosts:
        return blocked(f"tracker list {args.hosts} has no hosts")
    if args.signal:
        signals = []
        for s in args.signal:
            kind, _, val = s.partition(":")
            if kind not in ("cookie", "url") or not val:
                return blocked(f"--signal {s!r}: use cookie:NAME or url:REGEX")
            signals.append({"kind": kind, "value": val, "accept": None, "reject": None})
            base, _ = load_json(args.signals, "signals file")
            for known in (base or {}).get("signals", []):
                if known.get("kind") == kind and known.get("value") == val:
                    signals[-1].update(accept=known.get("accept"), reject=known.get("reject"))
        signals_src = "--signal " + ", ".join(args.signal)
    else:
        sdata, err = load_json(args.signals, "signals file")
        if err:
            return blocked(err)
        signals = sdata.get("signals", []) if isinstance(sdata, dict) else []
        signals_src = str(args.signals.name)

    # order requests by start time
    rows, untimed = [], []
    for i, e in enumerate(entries):
        t = parse_time(e.get("startedDateTime"))
        url = (e.get("request") or {}).get("url", "")
        if t is None:
            untimed.append(url or f"entry {i}")
            continue
        try:
            dur = max(float(e.get("time") or 0), 0)
        except (TypeError, ValueError):
            dur = 0
        end = t + datetime.timedelta(milliseconds=dur)
        rows.append({"i": i, "t": t, "end": end, "url": url, "e": e,
                     "method": (e.get("request") or {}).get("method", "GET")})
    if not rows:
        return blocked(f"{args.har.name}: no request has a readable startedDateTime")
    rows.sort(key=lambda r: (r["t"], r["i"]))
    t0 = rows[0]["t"]
    first_site = site_of(host_of(rows[0]["url"]))

    def at(t):
        return f"+{(t - t0).total_seconds():.1f}s"

    def short(url):
        p = urllib.parse.urlsplit(url)
        return f"{p.hostname}{p.path}"

    print(f"consent-tracking-check: {args.har.name}, {len(rows)} requests, choice {args.choice}")
    print(f"tracker list: {args.hosts.name}, {len(hosts)} hosts, {len(tcookies)} cookie names"
          + ("" if cfg.get("verified") else " (example list, not verified; extend it with your own hosts)"))
    rules_doc, _ = load_json(REFS / "rule-set.json", "rule set")
    if isinstance(rules_doc, dict) and isinstance(rules_doc.get("rule_set"), dict):
        rs = rules_doc["rule_set"]
        print(f"rule set: {str(rs.get('value', '')).split(':')[0]} (checked {rs.get('checked')}, "
              + ("verified" if rs.get("verified") else "not verified against the source") + ")")
    fails, warns, unverified = [], [], []
    findings = []

    def add(kind, rule, text):
        {"FAIL": fails, "WARN": warns, "NOT VERIFIED": unverified}[kind].append(text)
        findings.append({"level": kind, "rule": rule, "detail": text})

    for u in untimed:
        add("NOT VERIFIED", "time", f"{short(u)}: no readable start time, cannot place it before or after consent")

    # consent events: (time, lo, state, source)
    events = []
    seen_without = {}  # cookie name -> {host: last start time of a request without it}
    for r in rows:
        e, host = r["e"], host_of(r["url"])
        sent, set_ = request_cookies(e), response_cookies(e)
        body = (((e.get("request") or {}).get("postData") or {}).get("text") or "")
        for sig in signals:
            kind, val = sig.get("kind"), sig.get("value")
            if kind == "cookie":
                if val in set_:
                    events.append({"t": r["end"], "lo": None, "state": state_from(set_[val], sig),
                                   "src": f"cookie {val}={set_[val][:60]} set by {short(r['url'])}"})
                if val in sent:
                    lo = seen_without.get(val, {}).get(host, t0)
                    events.append({"t": r["t"], "lo": lo, "state": state_from(sent[val], sig),
                                   "src": f"cookie {val}={sent[val][:60]} first sent to {host}"})
                elif sent or headers(e.get("request"), "cookie") or host == host_of(rows[0]["url"]):
                    seen_without.setdefault(val, {})[host] = r["t"]
            elif kind == "url":
                try:
                    hit = re.search(val, r["url"])
                except re.error:
                    return blocked(f"signal pattern {val!r} is not a valid regular expression")
                if hit:
                    events.append({"t": r["t"], "lo": None, "state": state_from(r["url"] + " " + body, sig),
                                   "src": f"request {r['method']} {short(r['url'])}"})
    events.sort(key=lambda ev: ev["t"])
    # keep the first event per source kind and state
    signal, state_note = None, None
    if args.signal_time:
        st = parse_time(args.signal_time)
        if st is None:
            return blocked(f"--signal-time {args.signal_time!r} is not an ISO 8601 time")
        signal = {"t": st, "lo": None, "state": None, "src": "--signal-time"}
    if args.choice == "none":
        if events:
            add("WARN", "signal", f"a consent signal is in the capture though no choice was made "
                f"({events[0]['src']} at {at(events[0]['t'])}); was a stored choice reused? Use a fresh profile")
        signal = None
    elif events:
        same = [ev for ev in events if ev["state"] == args.choice]
        unknown = [ev for ev in events if ev["state"] == "unknown"]
        other = [ev for ev in events if ev["state"] not in (args.choice, "unknown")]
        chosen = same[0] if same else (unknown[0] if unknown else other[-1])
        for ev in other:
            if ev["t"] <= chosen["t"] and same:
                print(f"info: earlier consent value before the click: {ev['src']} at {at(ev['t'])}")
        if not same and other:
            add("FAIL", "recorded-state", f"you clicked {args.choice} but the recorded state is "
                f"{other[-1]['state']}: {other[-1]['src']} at {at(other[-1]['t'])}")
        elif not same:
            add("NOT VERIFIED", "recorded-state", f"the consent signal does not show which choice was recorded "
                f"({chosen['src']}); add accept and reject patterns for it to the signals file")
        else:
            state_note = f"recorded {args.choice}"
        if same and other and other[-1]["t"] > same[0]["t"]:
            add("FAIL", "recorded-state", f"the recorded state changed to {other[-1]['state']} after the click: "
                f"{other[-1]['src']} at {at(other[-1]['t'])}")
        if signal is None:
            signal = chosen
        elif chosen:
            state_note = (state_note or "") + f" ({chosen['src']})"
    if args.choice != "none" and signal is None:
        add("NOT VERIFIED", "signal", f"no consent signal found in the capture (looked for {signals_src}); "
            "pass --signal cookie:NAME or url:REGEX, or --signal-time with the click time")

    if signal:
        print(f"consent signal: {signal['src']} at {at(signal['t'])}" + (f", {state_note}" if state_note else ""))
    elif args.choice == "none":
        print("consent signal: none expected (no click); every tracker request counts as before consent")

    # tracker requests
    gcs_rx = re.compile(r"^G1([01-])([01-])$")
    counted = {"before": 0, "after": 0, "after_ok": 0}
    unlisted = {}
    for r in rows:
        url = r["url"]
        cat = next((c for v, c in hosts if match_host(url, v)), None)
        host = host_of(url)
        if cat is None:
            if host and site_of(host) != first_site:
                unlisted[host] = unlisted.get(host, 0) + 1
            continue
        level = policy.get(cat, "fail")
        gcs = gcs_of(r["e"])
        tag = f"{at(r['t'])} {r['method']} {short(url)} ({cat}" + (f", gcs={gcs})" if gcs else ")")
        denied_ping = bool(gcs and gcs_rx.match(gcs) and gcs_rx.match(gcs).groups() == ("0", "0"))
        if signal is None and args.choice != "none":
            counted["unplaced"] = counted.get("unplaced", 0) + 1
            continue  # the missing signal is reported as not verified above
        if signal is None or r["t"] < (signal["lo"] or signal["t"]):
            when = "before consent"
        elif signal["lo"] and r["t"] < signal["t"]:
            add("NOT VERIFIED", "timing", f"{tag}: between the last request without the consent cookie and the "
                "first with it; cannot tell which side of the click. Pass --signal-time")
            continue
        else:
            when = "after"
        if when == "before consent":
            counted["before"] += 1
            if level == "warn" or (denied_ping and args.allow_denied_pings):
                add("WARN", "before-consent", f"before consent: {tag}")
            else:
                add("FAIL", "before-consent", f"before consent: {tag}")
            continue
        counted["after"] += 1
        if args.choice == "reject" and level != "warn":
            if denied_ping and args.allow_denied_pings:
                add("WARN", "after-reject", f"after reject: {tag}, a denied consent mode ping")
            else:
                add("FAIL", "after-reject", f"after reject: {tag}")
        if gcs and gcs_rx.match(gcs):
            ad, an = gcs_rx.match(gcs).groups()
            if args.choice == "reject" and "1" in (ad, an):
                add("FAIL", "consent-mode", f"{tag}: consent mode says granted after reject")
            elif args.choice == "accept" and (ad, an) == ("0", "0"):
                add("FAIL", "consent-mode", f"{tag}: consent mode still says denied after accept")
            elif args.choice == "accept" and "0" in (ad, an):
                add("WARN", "consent-mode", f"{tag}: consent mode partly denied after accept")
        if args.choice == "accept":
            counted["after_ok"] += 1

    # tracking cookies
    def is_tcookie(name):
        return any(name == v or (m == "prefix" and name.startswith(v)) for v, m in tcookies)

    reported = set()
    for r in rows:
        if args.choice != "none" and signal is None:
            break
        before = signal is None or r["t"] < (signal["lo"] or signal["t"])
        for name in request_cookies(r["e"]):
            if before and is_tcookie(name) and ("sent", name) not in reported:
                reported.add(("sent", name))
                add("FAIL", "cookie", f"tracking cookie {name} sent to {host_of(r['url'])} at {at(r['t'])} before "
                    "consent (set before consent, or the capture was not made in a fresh profile)")
        for name in response_cookies(r["e"]):
            after_reject = args.choice == "reject" and not before
            if is_tcookie(name) and (before or after_reject) and ("set", name) not in reported:
                reported.add(("set", name))
                add("FAIL", "cookie", f"tracking cookie {name} set by {host_of(r['url'])} at {at(r['t'])} "
                    + ("before consent" if before else "after reject"))

    if args.choice == "accept" and signal and counted["after_ok"] == 0 and not unverified:
        add("WARN", "accept", "no listed tracker fired after accept; if the site uses trackers, the list may miss them")

    for level, items in (("FAIL", fails), ("NOT VERIFIED", unverified), ("WARN", warns)):
        for text in items:
            print(f"{level} {text}")
    if unlisted:
        print("third-party hosts not on the tracker list (not judged): "
              + ", ".join(f"{h} ({n})" for h, n in sorted(unlisted.items())))
    print(f"checked: {counted['before']} tracker requests before consent, {counted['after']} after"
          + ("" if args.choice == "none" else f" {args.choice}")
          + (f", {counted['unplaced']} not placed (no consent signal)" if counted.get("unplaced") else ""))
    print("This reports what the capture sent and when; it is not legal advice. A qualified person signs off.")

    if args.out:
        try:
            with open(args.out, "x", encoding="utf-8") as fh:
                json.dump({"har": str(args.har), "choice": args.choice, "findings": findings}, fh, indent=2)
            print(f"findings written to {args.out}")
        except FileExistsError:
            return blocked(f"{args.out} exists; this script never overwrites a file")

    if fails:
        rules = sorted({f["rule"] for f in findings if f["level"] == "FAIL"})
        print(f"RESULT fail: {len(fails)} finding(s): {', '.join(rules)}")
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s): " + unverified[0][:120])
        return 2
    print("RESULT pass" + (f" ({len(warns)} warning(s))" if warns else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
