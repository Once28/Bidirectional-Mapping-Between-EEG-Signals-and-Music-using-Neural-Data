#!/usr/bin/env node
// List the bugs a repository already fixed, and which fixes never got a test.
// Dependency-free: reads `git log` from the current checkout. Read-only.
import { spawnSync } from "node:child_process";

const HELP = `fix-history: find fixed bugs that have no test guarding them

Usage:
  node fix-history.mjs [options]

Reads the current repository's history and lists commits that fixed a bug
(a conventional "fix:" subject, or words such as fix, bug, regression,
hotfix, crash, revert), the source files each touched, and whether the same
commit added or changed a test. Files fixed more than once are listed as hot
spots. The fixes without tests are the candidates for a regression or
property test.

Options:
  --since WHEN     Only commits after this date or git period (default: 2 years ago)
  --limit N        Read at most N commits (default: 2000)
  --path DIR       Only commits touching this path
  --top N          Candidates and hot spots to list (default: 20)
  --json           Print JSON

A subject is only a lead: open the diff before writing a test for it.

Exit codes: 0 listed (including none found), 2 not a git repository or bad
arguments, which is not a pass.
`;

class Usage extends Error {}
function parse(argv) {
  const o = { since: "2 years ago", limit: 2000, path: "", top: 20, json: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i], v = () => { const x = argv[++i]; if (x === undefined || x.startsWith("--")) throw new Usage(`${a} needs a value`); return x; };
    if (a === "--help" || a === "-h") { process.stdout.write(HELP); process.exit(0); }
    else if (a === "--since") o.since = v();
    else if (a === "--limit") { o.limit = Number(v()); if (!Number.isInteger(o.limit) || o.limit < 1) throw new Usage("--limit takes a positive whole number"); }
    else if (a === "--top") { o.top = Number(v()); if (!Number.isInteger(o.top) || o.top < 1) throw new Usage("--top takes a positive whole number"); }
    else if (a === "--path") o.path = v();
    else if (a === "--json") o.json = true;
    else throw new Usage(`Unknown argument ${a}`);
  }
  return o;
}

const FIX = /^(fix|hotfix|bugfix)(\([^)]*\))?!?:|\b(fix(es|ed)?|bug|bugs|regression|hotfix|crash(es|ed)?|broken|revert)\b/i;
const NOT_FIX = /\b(prefix|suffix|fixture|typo|lint|format(ting)?|readme|changelog|docs?:)\b/i;
const TEST = /(^|\/)(tests?|__tests__|specs?|e2e|cypress|playwright)\/|\.(test|spec)\.[cm]?[jt]sx?$|_test\.(go|py|rb|exs?)$|(^|\/)test_[^/]+\.py$|Tests?\.(swift|kt|java|cs)$/i;
const SKIP = /(^|\/)(package-lock\.json|bun\.lockb?|yarn\.lock|pnpm-lock\.yaml|Cargo\.lock|go\.sum|CHANGELOG\.md)$|\.(md|mdx|txt|png|jpe?g|svg|gif|webp|lock)$/i;

function git(args) {
  const r = spawnSync("git", args, { encoding: "utf8", maxBuffer: 256 * 1024 * 1024 });
  if (r.error || r.status !== 0) throw new Usage((r.stderr || r.error?.message || "git failed").trim().split("\n")[0]);
  return r.stdout;
}

function main() {
  let o;
  try { o = parse(process.argv.slice(2)); git(["rev-parse", "--is-inside-work-tree"]); }
  catch (e) { process.stderr.write(`fix-history: ${e.message}\n${e instanceof Usage ? "Run with --help for usage.\n" : ""}`); process.exit(2); }
  const sep = "\u001e";
  const log = git(["log", "--no-merges", `--since=${o.since}`, `-n${o.limit}`, `--format=${sep}%H%x09%as%x09%s`, "--name-only", ...(o.path ? ["--", o.path] : [])]);
  const commits = log.split(sep).filter(Boolean).map(block => {
    const [head, ...files] = block.split("\n").filter(Boolean);
    const [sha, date, ...subject] = head.split("\t");
    return { sha, date, subject: subject.join("\t"), files };
  });
  const fixes = commits.filter(c => FIX.test(c.subject) && !(NOT_FIX.test(c.subject) && !/^(fix|hotfix|bugfix)/i.test(c.subject)));
  const hot = new Map();
  const rows = fixes.map(c => {
    const tests = c.files.filter(f => TEST.test(f));
    const source = c.files.filter(f => !TEST.test(f) && !SKIP.test(f));
    for (const f of source) hot.set(f, (hot.get(f) ?? 0) + 1);
    return { sha: c.sha.slice(0, 12), date: c.date, subject: c.subject, revert: /^revert/i.test(c.subject), source, tests, tested: tests.length > 0 };
  }).filter(r => r.source.length || r.tests.length);
  const heat = r => Math.max(0, ...r.source.map(f => hot.get(f) ?? 0));
  const candidates = rows.filter(r => !r.tested && r.source.length).sort((a, b) => heat(b) - heat(a) || b.date.localeCompare(a.date)).slice(0, o.top);
  const hotspots = [...hot].filter(([, n]) => n > 1).sort((a, b) => b[1] - a[1]).slice(0, o.top).map(([file, fixes]) => ({ file, fixes }));
  const tested = rows.filter(r => r.tested).length;
  const shallow = git(["rev-parse", "--is-shallow-repository"]).trim() === "true";
  const result = { shallow, commitsRead: commits.length, since: o.since, path: o.path || null, fixes: rows.length, fixesWithTests: tested,
    testedShare: rows.length ? Math.round((tested / rows.length) * 100) : null, candidates, hotspots };
  if (o.json) { process.stdout.write(JSON.stringify(result, null, 2) + "\n"); return; }
  const out = [`fix-history: ${commits.length} commits since ${o.since}${o.path ? ` under ${o.path}` : ""}; ${rows.length} fixes, ${tested} with a test in the same commit${rows.length ? ` (${result.testedShare}%)` : ""}`];
  if (shallow) out.push("Shallow clone: history is partial. Run git fetch --unshallow for the full record.");
  if (!rows.length) out.push("No fix commits found. Check the subjects with git log; this repo may not name fixes.");
  if (candidates.length) out.push("", "Fixes with no test (hottest files first):", ...candidates.map(c => `  ${c.sha} ${c.date} ${c.subject}${c.revert ? " [revert]" : ""}\n      ${c.source.slice(0, 4).join(", ")}${c.source.length > 4 ? ` +${c.source.length - 4}` : ""}`));
  if (hotspots.length) out.push("", "Files fixed more than once:", ...hotspots.map(h => `  ${h.fixes}x ${h.file}`));
  process.stdout.write(out.join("\n") + "\n");
}

main();
