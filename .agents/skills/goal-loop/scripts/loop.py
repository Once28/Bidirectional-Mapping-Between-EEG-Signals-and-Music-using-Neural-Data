#!/usr/bin/env python3
"""Carry a goal through plan -> do -> check -> replan rounds, kept in one ledger file (JSON).

The model does the work; this script keeps the ledger, runs the done-checks and says the next move.

  loop.py start "<goal>" --done "<cmd>" [--done "<cmd>" ...] --ledger NEW_FILE
          [--max-rounds 5] [--max-replans 2] [--timeout 300] [--workdir DIR]
      Records the goal and its done-checks: shell commands whose exit 0 means done. Refuses an existing
      ledger file. Stores a hash of the goal, the done-checks and the limits; every later command ends
      blocked if they changed. A second hash (seal) covers the whole ledger, so a hand edit of a check result,
      a step or a counter also ends blocked.
  loop.py check --ledger FILE
      Runs every done-check in the workdir (each with the timeout), records each exit code and the last
      lines of output in the ledger.
  loop.py next --ledger FILE
      Says the next move: plan (a new round), do step N, check, replan (a step was recorded failed), or
      ends blocked when the round or replan limit is reached, naming the last failure.
  loop.py plan --ledger FILE (--step "<text>" [--step ...] | --from-plan PLAN.md)
      Records the steps of a new round, or of a replan after a failed step. Accepted only when `next`
      says plan or replan. --from-plan reads the "## Task N: title" headings of a dev-pack plan file.
  loop.py record --ledger FILE --step N --status done|failed [--note "<what happened>"]
      Records a step outcome. A failed step needs a note: it is the failure the replan works from.
  loop.py report --ledger FILE
      Prints the round-by-round history and the final state.

End states (the last line printed):
  RESULT pass               every done-check passed on the latest check, with nothing recorded after it
  RESULT not verified: ...  the goal is not proven yet: a done-check failed or timed out, or the loop is
                            still running; the line names the next move
  blocked: ...              a round or replan limit was reached (the last failure is named), the done-checks
                            or limits changed since start, a command does not fit the loop's state, or the
                            ledger is missing, unreadable or already exists at start
  (fail is not used: a failing done-check means "not done yet", which is not verified.)
Exit codes: 0 pass, 1 fail (not used), 2 not verified or blocked.

Writes only the ledger named with --ledger. No network. Done-checks run as shell commands in the workdir
recorded at start.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import pathlib
import re
import signal
import subprocess
import sys
import tempfile

TAIL_LINES = 15
TAIL_WIDTH = 300
VERSION = 1


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def blocked(text):
    print(f"blocked: {text}")
    return 2


def fingerprint(led):
    fixed = {"goal": led["goal"], "done_checks": led["done_checks"], "limits": led["limits"], "workdir": led["workdir"]}
    return hashlib.sha256(json.dumps(fixed, sort_keys=True).encode("utf-8")).hexdigest()


def seal(led):
    """Hash of the whole ledger (minus this field): a hand edit of a check result, step or counter shows."""
    body = {k: v for k, v in led.items() if k != "seal"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()


def load(path):
    """Return (ledger, None) or (None, reason)."""
    p = pathlib.Path(path)
    if not p.is_file():
        return None, f"no ledger at {p}; start one with `loop.py start`"
    try:
        led = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"cannot read ledger {p}: {exc}"
    need = ("goal", "done_checks", "limits", "workdir", "hash", "rounds", "checks", "seq")
    if not isinstance(led, dict) or led.get("tool") != "goal-loop" or any(k not in led for k in need):
        return None, f"{p} is not a goal-loop ledger"
    if fingerprint(led) != led["hash"]:
        return None, ("the goal, done-checks or limits changed since start (hash mismatch). "
                      "Done-checks are fixed for the life of a loop: restore them, or start a new ledger with the user's agreement")
    if led.get("seal") != seal(led):
        return None, ("the ledger was edited outside loop.py (a check result, step, plan or counter changed; seal mismatch). "
                      "Only loop.py writes the ledger: start a new one with the user's agreement")
    return led, None


def save(path, led):
    p = pathlib.Path(path)
    led["seal"] = seal(led)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(led, indent=2) + "\n")
        os.replace(tmp, p)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def bump(led):
    led["seq"] += 1
    return led["seq"]


def tail(text):
    lines = [ln[:TAIL_WIDTH] for ln in text.splitlines() if ln.strip()]
    return lines[-TAIL_LINES:]


def run_one(cmd, workdir, timeout):
    try:
        proc = subprocess.Popen(cmd, shell=True, cwd=workdir, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
    except OSError as exc:
        return {"cmd": cmd, "exit": None, "timed_out": False, "tail": [f"could not start: {exc}"], "passed": False}
    try:
        out, _ = proc.communicate(timeout=timeout)
        return {"cmd": cmd, "exit": proc.returncode, "timed_out": False, "tail": tail(out or ""),
                "passed": proc.returncode == 0}
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        out, _ = proc.communicate()
        return {"cmd": cmd, "exit": None, "timed_out": True,
                "tail": tail(out or "") + [f"timed out after {timeout}s"], "passed": False}


def describe_check(res):
    if res["timed_out"]:
        return f"`{res['cmd']}` timed out"
    if res["exit"] is None:
        return f"`{res['cmd']}` could not start"
    return f"`{res['cmd']}` exit {res['exit']}"


def current(led):
    """Return (round, plan, records of that plan) for the latest round, or (None, None, [])."""
    if not led["rounds"]:
        return None, None, []
    rnd = led["rounds"][-1]
    plan = rnd["plans"][-1]
    recs = [r for r in rnd["records"] if r["plan"] == len(rnd["plans"])]
    return rnd, plan, recs


def last_seq(led):
    seqs = [0]
    for rnd in led["rounds"]:
        seqs += [p["seq"] for p in rnd["plans"]] + [r["seq"] for r in rnd["records"]]
    return max(seqs)


def decide(led):
    """Return (kind, text). kind: pass, plan, replan, do, check, blocked."""
    limits = led["limits"]
    last_check = led["checks"][-1] if led["checks"] else None
    if last_check and last_check["passed"] and last_check["seq"] > last_seq(led):
        return "pass", f"goal done: all {len(last_check['results'])} done-check(s) passed (check #{len(led['checks'])})"
    rnd, plan, recs = current(led)
    if rnd is None:
        return "plan", "plan round 1: write the steps, then record them with `plan`"
    failed = [r for r in recs if r["status"] == "failed"]
    if failed:
        f = failed[-1]
        where = f"round {rnd['round']} step {f['step']} ({plan['steps'][f['step'] - 1]}): {f['note']}"
        if led["replans"] >= limits["max_replans"]:
            return "blocked", f"replan limit ({limits['max_replans']}) reached; last failure: {where}"
        return "replan", (f"replan round {rnd['round']} (replan {led['replans'] + 1} of {limits['max_replans']}) "
                          f"from the recorded failure: {where}")
    done_steps = {r["step"] for r in recs}
    for i, text in enumerate(plan["steps"], start=1):
        if i not in done_steps:
            return "do", f"do step {i} of round {rnd['round']}: {text}"
    if not last_check or last_check["seq"] < last_seq(led):
        return "check", f"check: every step of round {rnd['round']} is recorded done; run the done-checks"
    failing = [describe_check(r) for r in last_check["results"] if not r["passed"]]
    if len(led["rounds"]) >= limits["max_rounds"]:
        return "blocked", f"round limit ({limits['max_rounds']}) reached; last failure: {'; '.join(failing)}"
    return "plan", (f"plan round {len(led['rounds']) + 1} from the failing done-check(s): {'; '.join(failing)}")


def finish(led):
    kind, text = decide(led)
    if kind == "pass":
        print(f"RESULT pass: {text}")
        return 0
    if kind == "blocked":
        return blocked(text)
    print(f"next: {kind}")
    print(f"RESULT not verified: goal not done yet; next: {text}")
    return 2


def cmd_start(args):
    path = pathlib.Path(args.ledger)
    if path.exists():
        return blocked(f"{path} exists; give a new ledger file (it is never overwritten)")
    goal = " ".join(args.goal).strip()
    if not goal:
        return blocked("the goal text is empty")
    checks = [c.strip() for c in args.done if c.strip()]
    if not checks:
        return blocked("no done-check given; pass --done with a command whose exit 0 means done")
    if args.max_rounds < 1 or args.max_replans < 0 or not math.isfinite(args.timeout) or args.timeout <= 0:
        return blocked("--max-rounds must be 1 or more, --max-replans 0 or more, --timeout a number of seconds above 0")
    workdir = pathlib.Path(args.workdir or os.getcwd()).resolve()
    if not workdir.is_dir():
        return blocked(f"--workdir {workdir} is not a folder")
    led = {"tool": "goal-loop", "version": VERSION, "created": now(), "goal": goal, "done_checks": checks,
           "limits": {"max_rounds": args.max_rounds, "max_replans": args.max_replans, "timeout": args.timeout},
           "workdir": str(workdir), "rounds": [], "checks": [], "replans": 0, "seq": 0}
    led["hash"] = fingerprint(led)
    led["seal"] = seal(led)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "x", encoding="utf-8") as fh:
            fh.write(json.dumps(led, indent=2) + "\n")
    except FileExistsError:
        return blocked(f"{path} exists; give a new ledger file (it is never overwritten)")
    except OSError as exc:
        return blocked(f"cannot write {path}: {exc}")
    print(f"ledger: {path}")
    print(f"goal: {goal}")
    for i, c in enumerate(checks, start=1):
        print(f"done-check {i}: {c}")
    print(f"limits: {args.max_rounds} round(s), {args.max_replans} replan(s), {args.timeout}s per done-check; workdir {workdir}")
    print("tip: run `check` now for a baseline; if every done-check already passes there is nothing to do")
    return finish(led)


def cmd_check(args):
    led, why = load(args.ledger)
    if why:
        return blocked(why)
    results = []
    for c in led["done_checks"]:
        res = run_one(c, led["workdir"], led["limits"]["timeout"])
        results.append(res)
        state = "pass" if res["passed"] else ("TIMEOUT" if res["timed_out"] else "FAIL")
        print(f"{state:7} {describe_check(res)}")
        for ln in res["tail"][-5:]:
            print(f"    {ln}")
    rnd = led["rounds"][-1]["round"] if led["rounds"] else 0
    entry = {"seq": bump(led), "at": now(), "round": rnd, "passed": all(r["passed"] for r in results), "results": results}
    led["checks"].append(entry)
    save(args.ledger, led)
    failing = [describe_check(r) for r in results if not r["passed"]]
    print(f"check #{len(led['checks'])} (round {rnd}): {len(results) - len(failing)} of {len(results)} done-check(s) pass")
    if entry["passed"]:
        if rnd == 0:
            print("every done-check passed before any plan: nothing to do")
        return finish(led)
    print(f"failing: {'; '.join(failing)}")
    kind, text = decide(led)
    if kind == "blocked":
        return blocked(text)
    print(f"next: {kind}")
    print(f"RESULT not verified: {len(failing)} of {len(results)} done-check(s) fail: {'; '.join(failing)}; next: {text}")
    return 2


def steps_from_plan(path):
    p = pathlib.Path(path)
    if not p.is_file():
        return None, f"--from-plan {p} is not a file"
    found = re.findall(r"^##\s+Task\s+\d+\s*[:.\-]\s*(.+?)\s*$", p.read_text(encoding="utf-8"), re.M)
    if not found:
        return None, f"no '## Task N: title' headings in {p}"
    return found, None


def cmd_plan(args):
    led, why = load(args.ledger)
    if why:
        return blocked(why)
    kind, text = decide(led)
    if kind not in ("plan", "replan"):
        if kind == "blocked":
            return blocked(text)
        if kind == "pass":
            return blocked("the goal is already done (the latest check passed); nothing to plan")
        return blocked(f"a plan is not due: {text}. A replan needs a step recorded failed first")
    if args.from_plan:
        steps, why = steps_from_plan(args.from_plan)
        if why:
            return blocked(why)
    else:
        steps = [s.strip() for s in (args.step or []) if s.strip()]
    if not steps:
        return blocked("no steps; pass --step for each step, or --from-plan with a plan file")
    entry = {"seq": bump(led), "at": now(), "steps": steps, "source": args.from_plan or "inline"}
    if kind == "plan":
        entry["from"] = text
        led["rounds"].append({"round": len(led["rounds"]) + 1, "plans": [entry], "records": []})
        label = f"round {len(led['rounds'])}"
    else:
        led["replans"] += 1
        entry["from"] = text
        led["rounds"][-1]["plans"].append(entry)
        label = f"round {led['rounds'][-1]['round']}, replan {led['replans']}"
    save(args.ledger, led)
    print(f"plan recorded for {label}: {len(steps)} step(s)")
    for i, s in enumerate(steps, start=1):
        print(f"  {i}. {s}")
    return finish(led)


def cmd_record(args):
    led, why = load(args.ledger)
    if why:
        return blocked(why)
    rnd, plan, recs = current(led)
    if rnd is None:
        return blocked("no plan yet; record a plan before recording steps")
    if any(r["status"] == "failed" for r in recs):
        return blocked("a step of this plan already failed; replan before recording more steps")
    if not 1 <= args.step <= len(plan["steps"]):
        return blocked(f"step {args.step} is not in the current plan (steps 1 to {len(plan['steps'])})")
    if any(r["step"] == args.step for r in recs):
        return blocked(f"step {args.step} of the current plan is already recorded")
    note = (args.note or "").strip()
    if args.status == "failed" and not note:
        return blocked("a failed step needs --note with what failed (the error line or check output)")
    rnd["records"].append({"seq": bump(led), "at": now(), "plan": len(rnd["plans"]), "step": args.step,
                           "status": args.status, "note": note})
    save(args.ledger, led)
    print(f"recorded: round {rnd['round']} step {args.step} {args.status}" + (f": {note}" if note else ""))
    return finish(led)


def cmd_report(args):
    led, why = load(args.ledger)
    if why:
        return blocked(why)
    lim = led["limits"]
    print(f"goal: {led['goal']}")
    print(f"done-checks: " + "; ".join(f"`{c}`" for c in led["done_checks"]))
    print(f"limits: {lim['max_rounds']} round(s), {lim['max_replans']} replan(s), {lim['timeout']}s per check; "
          f"used: {len(led['rounds'])} round(s), {led['replans']} replan(s)")
    events = []
    for c in led["checks"]:
        events.append((c["seq"], "check", c))
    for rnd in led["rounds"]:
        for i, p in enumerate(rnd["plans"], start=1):
            events.append((p["seq"], "plan", (rnd["round"], i, p)))
        for r in rnd["records"]:
            events.append((r["seq"], "record", (rnd["round"], r)))
    for _, kind, item in sorted(events, key=lambda e: e[0]):
        if kind == "check":
            ok = sum(1 for r in item["results"] if r["passed"])
            print(f"  [check] round {item['round']}: {ok} of {len(item['results'])} pass"
                  + ("" if item["passed"] else ": " + "; ".join(describe_check(r) for r in item["results"] if not r["passed"])))
        elif kind == "plan":
            rnum, i, p = item
            head = f"round {rnum}" + (f" replan {i - 1}" if i > 1 else "")
            print(f"  [plan]  {head}: {len(p['steps'])} step(s); from: {p['from']}")
            for n, s in enumerate(p["steps"], start=1):
                print(f"          {n}. {s}")
        else:
            rnum, r = item
            print(f"  [step]  round {rnum} step {r['step']}: {r['status']}" + (f": {r['note']}" if r["note"] else ""))
    if not events:
        print("  nothing recorded yet")
    return finish(led)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("start", help="record the goal and its done-checks in a NEW ledger")
    s.add_argument("goal", nargs="+")
    s.add_argument("--done", action="append", required=True, help="a shell command whose exit 0 means done (repeat)")
    s.add_argument("--ledger", required=True, help="a NEW ledger file, e.g. .mstack/goals/<name>.json")
    s.add_argument("--max-rounds", type=int, default=5)
    s.add_argument("--max-replans", type=int, default=2)
    s.add_argument("--timeout", type=float, default=300, help="seconds per done-check (default 300)")
    s.add_argument("--workdir", help="folder the done-checks run in (default: the current folder)")
    for name, helptext in (("check", "run every done-check and record the result"),
                           ("next", "say the next move"), ("report", "print the history and the final state")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--ledger", required=True)
    p = sub.add_parser("plan", help="record the steps of a new round or a replan")
    p.add_argument("--ledger", required=True)
    p.add_argument("--step", action="append", help="one step (repeat in order)")
    p.add_argument("--from-plan", help="read steps from the '## Task N: title' headings of a plan file")
    r = sub.add_parser("record", help="record a step outcome")
    r.add_argument("--ledger", required=True)
    r.add_argument("--step", type=int, required=True)
    r.add_argument("--status", choices=["done", "failed"], required=True)
    r.add_argument("--note", help="what happened; required for failed")
    args = parser.parse_args()
    if args.command == "next":
        led, why = load(args.ledger)
        return blocked(why) if why else finish(led)
    return {"start": cmd_start, "check": cmd_check, "plan": cmd_plan, "record": cmd_record, "report": cmd_report}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
