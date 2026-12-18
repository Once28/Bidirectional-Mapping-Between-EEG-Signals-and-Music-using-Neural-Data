#!/usr/bin/env python3
"""Measure one mstack skill before and after a single proposed change, and give the ratchet verdict.

Commands:

  baseline <skill-dir> --results <results.json> [--evals AGG.json ...] [--out NEW.json]
      Reads the skill's recorded scores (trigger, silence, benefit, worse) from the pack's results.json and,
      from saved `claude plugin eval` output (aggregate-result.json or a --json file), the cases that failed:
      fire prompts where the skill did not start, quiet prompts where it did, and task graders that failed,
      each with the grader's own explanation. Writes a NEW baseline file and prints what failed and why.

  measure <skill-dir> --evals AGG.json [AGG.json ...] [--out NEW.json]
      The same, but the scores come only from the given eval output. Used for the run after the change.

  guard <repo> --base <ref> [--skill <name>]
      Lists every path that differs between <ref> and the working tree (commits, staged, unstaged and
      untracked files, and commits later undone in the working tree; .mstack/ state is skipped). Passes only when all
      of them are the skill's SKILL.md or prose .md files under its references/ that its scripts do not name, and none
      is a symbolic link. Anything else (tests, graders, evals, tools/, hooks,
      results.json, the skill's scripts, other skills) fails. The skill is taken from --skill or from a
      branch named evolve/<skill>-<date>.

  compare <baseline.json> <after.json>
      The ratchet. pass: no score dropped (trigger not lower, silence not higher, benefit not lower,
      worse not higher) and at least one rose. fail: a score dropped, or none rose. not verified: the after
      run is partial, a score is missing, a score was measured on a different number of cases, or the after
      run used fewer runs per case than the baseline.

Exit codes: 0 pass, 1 fail, 2 not verified or blocked. The last line printed is RESULT pass,
RESULT fail: <why>, RESULT not verified: <what> or blocked: <what is needed>.
The script never changes the skill, the tests or results.json, never overwrites a file and makes no
network calls. guard runs read-only git commands.
"""
import argparse
import datetime
import json
import pathlib
import re
import shutil
import subprocess
import sys

KINDS = ("trigger", "silence", "benefit", "worse")
HIGHER_IS_BETTER = {"trigger": True, "silence": False, "benefit": True, "worse": False}
SKILL_ONLY = {"ran-script", "end-state"}
SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
BRANCH = re.compile(r"^evolve/([a-z0-9]+(?:-[a-z0-9]+)*?)-\d{4}-\d{2}-\d{2}$")


class Stop(Exception):
    """End the command with a given exit code and last line."""

    def __init__(self, code, line):
        super().__init__(line)
        self.code, self.line = code, line


def blocked(what):
    return Stop(2, f"blocked: {what}")


# ---------- reading eval output ----------

def run_failed(run, kind):
    """A run that never really happened (usage limit, sign-in, API error). Same rule as tools/record_results.py."""
    error = str(run.get("error") or "")
    if kind == "quiet" and error.startswith("timed out"):
        return False
    return bool(error) and "maximum number of turns" not in error


def fair_score(run):
    graders = [g for g in run.get("graders") or []
               if g.get("scored", True) and not g.get("withOnly") and g.get("name") not in SKILL_ONLY]
    total = sum(g.get("weight", 1) for g in graders)
    if not total:
        return None
    return sum(g.get("weight", 1) for g in graders if g.get("passed")) / total


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def load_json(path, what):
    if not path.is_file():
        raise blocked(f"{what} {path} is not a file")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise blocked(f"{what} {path} is not valid JSON ({exc})")


def read_evals(skill, paths):
    """Cases for this skill from eval output files; a later run of the same case replaces an earlier one."""
    loaded = []
    for path in paths:
        data = load_json(path, "eval output")
        if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
            raise blocked(f"{path} has no 'cases' list; give aggregate-result.json or a `claude plugin eval --json` file")
        loaded.append((str(data.get("startedAt", "")), path, data))
    loaded.sort(key=lambda item: item[0])
    cases, partial, cost, files = {}, [], 0.0, []
    for _, path, data in loaded:
        mine = [c for c in data["cases"] if str(c.get("name", "")).startswith(skill + ".")]
        if not mine:
            continue
        files.append(str(path))
        if data.get("partial"):
            partial.append(f"{path} is marked partial (cost ceiling or sign-in problem)")
        for case in mine:
            cases[case["name"]] = case
            for runs in (case.get("arms") or {}).values():
                cost += sum(float(r.get("costUsd") or 0) + float(r.get("judgeCostUsd") or 0) for r in runs)
    return cases, partial, cost, files


def first_failed_graders(runs):
    """Graders that failed in a majority of runs, with the first explanation seen."""
    seen = {}
    for run in runs:
        for g in run.get("graders") or []:
            entry = seen.setdefault(g.get("name", "?"), {"failed": 0, "runs": 0, "explanation": "", "with_only":
                                                         bool(g.get("withOnly")) or g.get("name") in SKILL_ONLY})
            entry["runs"] += 1
            if not g.get("passed"):
                entry["failed"] += 1
                if not entry["explanation"]:
                    entry["explanation"] = str(g.get("explanation") or g.get("evidence") or "")[:300]
    return [{"grader": name, "failed": f"{e['failed']}/{e['runs']}", "explanation": e["explanation"],
             "with_only": e["with_only"]}
            for name, e in seen.items() if e["failed"] * 2 > e["runs"]]


def summarise(skill, cases):
    counts = {k: [0, 0] for k in ("trigger", "silence", "benefit")}
    worse, failing, broken = 0, {"fire": [], "quiet": [], "task": []}, []
    runs_seen = {"trigger": set(), "benefit": set()}
    for name in sorted(cases):
        case = cases[name]
        parts = name.split(".")
        if len(parts) < 3 or parts[1] not in ("fire", "quiet", "task"):
            continue
        kind = parts[1]
        arms = case.get("arms") or {}
        all_with = arms.get("with", [])
        with_runs = [r for r in all_with if not run_failed(r, kind)]
        bad = len(all_with) - len(with_runs) + sum(1 for r in arms.get("without", []) if run_failed(r, kind))
        if bad:
            broken.append(f"{name}: {bad} run(s) did not run (usage limit, sign-in or API error)")
        if not with_runs:
            continue
        passed = sum(1 for r in with_runs if r.get("passed")) * 2 > len(with_runs)
        prompt = str(case.get("promptMarkdown", "")).strip()
        if kind == "fire":
            runs_seen["trigger"].add(len(all_with))
            counts["trigger"][0] += passed
            counts["trigger"][1] += 1
            if not passed:
                failing["fire"].append({"case": name, "prompt": prompt, "why": "; ".join(
                    g["explanation"] for g in first_failed_graders(with_runs)) or "skill did not start"})
        elif kind == "quiet":
            runs_seen["trigger"].add(len(all_with))
            counts["silence"][0] += not passed
            counts["silence"][1] += 1
            if not passed:
                failing["quiet"].append({"case": name, "prompt": prompt, "why": "; ".join(
                    g["explanation"] for g in first_failed_graders(with_runs)) or "skill started"})
        else:
            runs_seen["benefit"].add(len(all_with))
            with_mean = mean(fair_score(r) for r in with_runs)
            without_mean = mean(fair_score(r) for r in arms.get("without", []) if not run_failed(r, kind))
            if with_mean is not None and without_mean is not None:
                counts["benefit"][0] += with_mean > without_mean
                counts["benefit"][1] += 1
                worse += with_mean < without_mean
            graders = first_failed_graders(with_runs)
            better = with_mean is not None and without_mean is not None and with_mean > without_mean
            if graders or not better:
                failing["task"].append({"case": name, "with": with_mean, "without": without_mean,
                                        "failed_graders": graders})
    scores = {}
    for kind, (hit, total) in counts.items():
        if total:
            scores[kind] = f"{hit}/{total}"
    if counts["benefit"][1]:
        scores["worse"] = worse
    runs = {k: max(v) for k, v in runs_seen.items() if v}
    return scores, failing, broken, runs


def parse_score(kind, value):
    """'9/10' -> (9, 10); worse is a plain count -> (n, None)."""
    if kind == "worse":
        if isinstance(value, int) and value >= 0:
            return value, None
        raise ValueError(f"worse should be a whole number, got {value!r}")
    match = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", str(value))
    if not match or int(match.group(1)) > int(match.group(2)):
        raise ValueError(f"{kind} should look like 9/10, got {value!r}")
    return int(match.group(1)), int(match.group(2))


# ---------- baseline and measure ----------

def skill_name(skill_dir):
    if not (skill_dir / "SKILL.md").is_file():
        raise blocked(f"{skill_dir} has no SKILL.md; give the skill's folder, e.g. packs/money/skills/runway")
    return skill_dir.resolve().name


def default_out(skill, label):
    return pathlib.Path(".mstack") / "evolve" / f"{skill}-{label}-{datetime.date.today().isoformat()}.json"


def write_new(path, data):
    if path.exists():
        raise blocked(f"{path} exists; this script never overwrites a file, give a new --out")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {path}")


def cmd_measure(args, label):
    skill = skill_name(args.skill_dir)
    print(f"skill: {skill} ({args.skill_dir})")
    scores, source = {}, {}
    smoke = False
    record = {}
    if label == "baseline":
        results = load_json(args.results, "results file")
        record = results.get(skill) if isinstance(results, dict) else None
        if not isinstance(record, dict):
            raise blocked(f"{args.results} has no entry for '{skill}'; run its trigger and task tests first")
        for kind in KINDS:
            if kind in record:
                try:
                    parse_score(kind, record[kind])
                except ValueError as exc:
                    raise blocked(f"{args.results}: {exc}")
                scores[kind], source[kind] = record[kind], str(args.results)
        smoke = record.get("kind") == "smoke"
    cases, partial, cost, files = read_evals(skill, args.evals or [])
    found, failing, broken, runs = summarise(skill, cases)
    if label == "after":
        scores = found
        source = {k: "eval output" for k in found}
    elif found:
        for kind in KINDS:
            if kind in found and kind in scores and found[kind] != scores[kind]:
                print(f"note: {kind} in the eval output is {found[kind]}, results.json says {scores[kind]}; "
                      f"the recorded figure is used")
    if args.evals and not files:
        raise blocked(f"none of the eval files has a case named {skill}.*")
    if not scores:
        raise blocked(f"no scores for '{skill}': results.json has none and no eval output was given" if label == "baseline"
                      else f"no usable cases for '{skill}' in the eval output")
    data = {
        "skill": skill, "skill_dir": str(args.skill_dir), "kind": label,
        "made": datetime.datetime.now().isoformat(timespec="seconds"),
        "scores": scores, "source": source,
        "runs": {"trigger": record.get("runs", runs.get("trigger")), "benefit": record.get("benefit_runs", runs.get("benefit"))}
        if label == "baseline" else runs,
        "partial": partial + broken, "smoke": smoke,
        "failing": failing, "eval_files": files, "eval_cost_usd": round(cost, 4),
    }
    print("scores: " + ", ".join(f"{k} {v}" for k, v in scores.items()))
    for kind, items in failing.items():
        for item in items:
            if kind == "task":
                print(f"failed task {item['case']}: with {fmt(item['with'])}, without {fmt(item['without'])}")
                for g in item["failed_graders"]:
                    tag = " (with-only)" if g["with_only"] else ""
                    print(f"    grader {g['grader']}{tag} failed {g['failed']}: {g['explanation']}")
            else:
                print(f"failed {kind} {item['case']}: \"{item['prompt']}\" -> {item['why']}")
    if not files:
        print("no eval output given: scores only, no failing case names")
    else:
        print(f"eval files read: {len(files)}; those runs of this skill cost about ${cost:.2f} at list price")
    for line in partial + broken:
        print(f"partial: {line}")
    write_new(args.out or default_out(skill, label), data)
    if partial or broken:
        raise Stop(2, "RESULT not verified: some runs are partial or did not run; the failing list may be incomplete")
    if smoke:
        raise Stop(2, "RESULT not verified: the recorded scores come from a smoke test, not the full ten prompts")
    if label == "baseline" and not files:
        raise Stop(2, "RESULT not verified: no eval output, so the failing cases are unknown")
    nothing = not any(failing.values())
    return Stop(0, "RESULT pass" + (": nothing failed, there is nothing to improve" if nothing else ""))


def fmt(value):
    return "n/a" if value is None else f"{value:.2f}"


# ---------- guard ----------

def git(repo, *argv):
    proc = subprocess.run(["git", "-C", str(repo), *argv], capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr.strip()


def cmd_guard(args):
    if not shutil.which("git"):
        raise blocked("git is not installed")
    repo = args.repo
    code, top, err = git(repo, "rev-parse", "--show-toplevel")
    if code:
        raise blocked(f"{repo} is not a git repository ({err})")
    root = pathlib.Path(top.strip())
    code, _, err = git(root, "rev-parse", "--verify", "--quiet", args.base + "^{commit}")
    if code:
        raise blocked(f"base '{args.base}' is not a commit in {root}")
    skill = args.skill
    if skill and not SKILL_NAME.match(skill):
        raise blocked(f"--skill '{skill}' is not a skill name (lower case words joined by hyphens)")
    _, branch, _ = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    branch = branch.strip()
    if not skill:
        match = BRANCH.match(branch)
        if not match:
            raise blocked(f"branch '{branch}' is not evolve/<skill>-<YYYY-MM-DD>; give --skill")
        skill = match.group(1)
    found = sorted(root.glob(f"packs/*/skills/{skill}/SKILL.md"))
    if len(found) != 1:
        raise blocked(f"skill '{skill}' found {len(found)} times under packs/*/skills/")
    skill_rel = found[0].parent.relative_to(root).as_posix()
    print(f"repo: {root}\nbranch: {branch}\nbase: {args.base}\nskill: {skill_rel}")

    paths = set()
    for argv in (("diff", "--name-only", "--no-renames", args.base),
                 ("diff", "--name-only", "--no-renames", "--cached", args.base),
                 ("diff", "--name-only", "--no-renames", args.base, "HEAD"),
                 ("ls-files", "--others", "--exclude-standard")):
        code, out, err = git(root, *argv)
        if code:
            raise blocked(f"git {' '.join(argv)} failed: {err}")
        paths |= {p for p in out.splitlines() if p.strip()}
    if not paths:
        print("no file differs from the base")
        return Stop(0, "RESULT pass: nothing changed against the base")

    scripts_text = ""
    for script in (root / skill_rel / "scripts").glob("*") if (root / skill_rel / "scripts").is_dir() else []:
        if script.is_file():
            scripts_text += script.read_text(encoding="utf-8", errors="replace")
    outside = []
    state = sorted(p for p in paths if p.startswith(".mstack/"))
    if state:
        print(f"skipped {len(state)} path(s) under .mstack/ (this skill's own state files)")
    paths -= set(state)
    if not paths:
        return Stop(0, "RESULT pass: nothing changed against the base outside .mstack/")
    for path in sorted(paths):
        why = judge(path, skill_rel, scripts_text)
        if why is None and path != f"{skill_rel}/SKILL.md" and is_link(root, path):
            why = "a symbolic link; it can point anywhere, so only plain files may change"
        print(f"{'ok ' if why is None else 'BAD'} {path}" + ("" if why is None else f"  ({why})"))
        if why:
            outside.append(path)
    if outside:
        return Stop(1, f"RESULT fail: {len(outside)} changed path(s) outside {skill_rel}/SKILL.md and its references/")
    return Stop(0, f"RESULT pass: {len(paths)} changed path(s), all inside {skill_rel}/SKILL.md or references/")


def is_link(root, path):
    """True when the path is a symbolic link in the working tree, the index or the last commit."""
    if (root / path).is_symlink():
        return True
    for argv in (("ls-files", "-s", "--", path), ("ls-tree", "HEAD", "--", path)):
        _, out, _ = git(root, *argv)
        if out.startswith("120000"):
            return True
    return False


def judge(path, skill_rel, scripts_text):
    """None when the path may change; otherwise the reason it may not."""
    if path == f"{skill_rel}/SKILL.md":
        return None
    if path.startswith(f"{skill_rel}/references/"):
        name = path.rsplit("/", 1)[-1]
        if name and name in scripts_text:
            return "a reference file the skill's scripts read; it changes the verdict"
        if not name.lower().endswith(".md"):
            return "only prose .md files in references/ may change; data files can feed the scripts"
        return None
    if path.startswith(f"{skill_rel}/scripts/"):
        return "the skill's own scripts hold its verdict logic"
    if path.endswith("results.json"):
        return "recorded results are written only by tools/record_results.py"
    if re.match(r"packs/[^/]+/tests/", path):
        return "tests, fixtures and graders"
    if re.match(r"packs/[^/]+/evals/", path):
        return "generated eval cases"
    if path.startswith("tools/"):
        return "the repository's tools, including the validator"
    if "hook" in path.lower() or path.startswith(".claude/") or path.startswith(".github/"):
        return "hooks or settings"
    if path.startswith("standard/"):
        return "the standard"
    if re.match(r"packs/[^/]+/skills/", path):
        return "another skill"
    return "outside the skill"


# ---------- compare ----------

def cmd_compare(args):
    before = load_json(args.baseline, "baseline")
    after = load_json(args.after, "after file")
    for label, data in (("baseline", before), ("after", after)):
        if not isinstance(data, dict) or not isinstance(data.get("scores"), dict):
            raise blocked(f"the {label} file has no 'scores'; make it with `evolve.py baseline` or `evolve.py measure`")
    if after.get("kind") == "baseline":
        raise blocked("the after file is a baseline file; make the after file with `evolve.py measure` on the rerun")
    if before.get("skill") != after.get("skill"):
        raise blocked(f"the files are for different skills ({before.get('skill')} and {after.get('skill')})")
    print(f"skill: {before.get('skill')}")
    print(f"{'score':<9}{'before':>9}{'after':>9}  change")
    dropped, rose, unsure = [], [], []
    for kind in KINDS:
        b, a = before["scores"].get(kind), after["scores"].get(kind)
        if b is None and a is None:
            continue
        if b is None:
            print(f"{kind:<9}{'-':>9}{str(a):>9}  not in the baseline, not compared")
            continue
        if a is None:
            print(f"{kind:<9}{str(b):>9}{'-':>9}  NOT MEASURED after the change")
            unsure.append(f"{kind} was not measured after the change")
            continue
        try:
            (bh, bt), (ah, at) = parse_score(kind, b), parse_score(kind, a)
        except ValueError as exc:
            raise blocked(str(exc))
        if bt != at:
            print(f"{kind:<9}{str(b):>9}{str(a):>9}  different number of cases, not comparable")
            unsure.append(f"{kind} was measured on {at} cases after and {bt} before")
            continue
        better = (ah > bh) if HIGHER_IS_BETTER[kind] else (ah < bh)
        worse = (ah < bh) if HIGHER_IS_BETTER[kind] else (ah > bh)
        word = "better" if better else "WORSE" if worse else "same"
        print(f"{kind:<9}{str(b):>9}{str(a):>9}  {word}")
        (rose if better else dropped if worse else []).append(kind)
    for note in after.get("partial") or []:
        unsure.append(f"after run partial: {note}")
    if after.get("smoke"):
        unsure.append("after scores come from a smoke test")
    br, ar = before.get("runs") or {}, after.get("runs") or {}
    for key in ("trigger", "benefit"):
        if br.get(key) and ar.get(key) and ar[key] < br[key]:
            print(f"note: {key} runs per case fell from {br[key]} to {ar[key]}; fewer runs make a result noisier")
            unsure.append(f"{key} ran {ar[key]} time(s) per case after the change and {br[key]} before; rerun with --runs {br[key]}")
    for line in unsure:
        print(f"not verified: {line}")
    if dropped:
        return Stop(1, f"RESULT fail: {', '.join(dropped)} got worse; the change is not kept")
    if unsure:
        return Stop(2, f"RESULT not verified: {unsure[0]}")
    if not rose:
        return Stop(1, "RESULT fail: no score rose; the ratchet keeps a change only when one does")
    return Stop(0, f"RESULT pass: {', '.join(rose)} got better and nothing got worse")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("baseline", help="recorded scores plus failing cases, before the change")
    p.add_argument("skill_dir", type=pathlib.Path)
    p.add_argument("--results", type=pathlib.Path, required=True, help="the pack's tests/results.json")
    p.add_argument("--evals", type=pathlib.Path, nargs="*", default=[], help="saved eval output files")
    p.add_argument("--out", type=pathlib.Path, help="new file to write (default .mstack/evolve/<skill>-baseline-<date>.json)")
    p = sub.add_parser("measure", help="scores from new eval output, after the change")
    p.add_argument("skill_dir", type=pathlib.Path)
    p.add_argument("--evals", type=pathlib.Path, nargs="+", required=True)
    p.add_argument("--out", type=pathlib.Path, help="new file to write (default .mstack/evolve/<skill>-after-<date>.json)")
    p = sub.add_parser("guard", help="fail when the change touches anything but SKILL.md and references/")
    p.add_argument("repo", type=pathlib.Path)
    p.add_argument("--base", required=True, help="branch or commit the evolve branch started from")
    p.add_argument("--skill", help="skill name (default: from the branch name evolve/<skill>-<date>)")
    p = sub.add_parser("compare", help="ratchet verdict: baseline against after")
    p.add_argument("baseline", type=pathlib.Path)
    p.add_argument("after", type=pathlib.Path)
    args = parser.parse_args()
    try:
        if args.command == "baseline":
            end = cmd_measure(args, "baseline")
        elif args.command == "measure":
            end = cmd_measure(args, "after")
        elif args.command == "guard":
            end = cmd_guard(args)
        else:
            end = cmd_compare(args)
    except Stop as stop:
        end = stop
    print(end.line)
    return end.code


if __name__ == "__main__":
    sys.exit(main())
