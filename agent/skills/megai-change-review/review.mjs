#!/usr/bin/env node
// Independent change review: builds a bounded packet from `git diff <base>...HEAD` and runs
// a fresh, read-only Pi reviewer on it. Usage (from the task worktree root):
//   node review.mjs [--base REF] [--model provider/id[:thinking]] [--goal-file PATH]
//                   [--fail-on low|medium|high|critical] [--packet-only] [--timeout-min N]
// Exit codes: 0 report written, 2 usage/setup error, malformed report or cut/unreadable CHECKS.md,
// 3 with --fail-on: a finding at that level, a FAIL project check or a check removed from CHECKS.md.
import { execFileSync, spawn } from 'node:child_process';
import { rmSync } from 'node:fs';
import { existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DEFAULT_MODEL, LIMITS, READ_ONLY_TOOLS, REVIEWER_SYSTEM, atLeast, buildPacket, modelListed, parseReport, redact, securityContextsFor, validModel, validRef } from './review-core.mjs';

const fail = msg => { console.error(`review: ${msg}`); process.exit(2); };
const args = process.argv.slice(2);
const opt = { base: null, model: DEFAULT_MODEL, goalFile: null, failOn: null, packetOnly: false, timeoutMin: 15 };
for (let i = 0; i < args.length; i++) {
  const a = args[i], v = () => args[++i] ?? fail(`${a} needs a value`);
  if (a === '--base') opt.base = v();
  else if (a === '--model') opt.model = v();
  else if (a === '--goal-file') opt.goalFile = v();
  else if (a === '--fail-on') opt.failOn = v();
  else if (a === '--packet-only') opt.packetOnly = true;
  else if (a === '--timeout-min') opt.timeoutMin = Number(v());
  else fail(`unknown argument ${a}`);
}
if (!validModel(opt.model)) fail('invalid --model (use provider/id or provider/id:thinking)');
if (opt.failOn && !['low', 'medium', 'high', 'critical'].includes(opt.failOn)) fail('invalid --fail-on');
if (!(opt.timeoutMin >= 1 && opt.timeoutMin <= 60)) fail('--timeout-min must be 1..60');

const env = { ...process.env };
for (const k of ['GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR']) delete env[k];
env.GIT_OPTIONAL_LOCKS = '0';
env.GIT_NO_LAZY_FETCH = '1'; // a partial clone must not contact its promisor remote while we read
// Never let an uncaught error print captured Git output (it may hold unredacted diff text).
process.on('uncaughtException', e => { console.error(`review: ${String(e?.message ?? e).split('\n')[0].slice(0, 200)}`); process.exit(2); });
// No repo-configured helpers (external diff, textconv, fsmonitor) run while building the packet.
const git = (...a) => execFileSync('git', ['-c', 'core.fsmonitor=false', '-c', 'diff.external=', ...a], { env, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 });
let root;
try { root = git('rev-parse', '--show-toplevel').trim(); } catch { fail('run from inside a Git worktree'); }
process.chdir(root);
const exists = ref => { try { git('rev-parse', '--verify', '--quiet', `${ref}^{commit}`); return true; } catch { return false; } };
const base = opt.base ?? ['origin/dev', 'dev', 'origin/main', 'main'].find(exists);
if (!base || !validRef(base) || !exists(base)) fail(`base ref not found or invalid: ${base ?? '(none)'}`);
// Pin both ends once so every later read describes the same snapshot.
const head = git('rev-parse', '--verify', 'HEAD^{commit}').trim();
const baseSha = git('rev-parse', '--verify', `${base}^{commit}`).trim();
const range = `${baseSha}...${head}`;
const NOHELPERS = ['--no-ext-diff', '--no-textconv'];
// NUL-separated, unquoted names; no rename pairing, so a file moved out of a zone counts on both sides.
const files = git('-c', 'core.quotePath=false', 'diff', ...NOHELPERS, '--no-renames', '--name-only', '-z', range).split('\0').filter(Boolean);
if (!files.length) fail(`no committed changes in ${range}`);
let goal = '';
if (opt.goalFile) {
  try {
    const st = lstatSync(opt.goalFile);
    if (!st.isFile() || st.size > LIMITS.context * 4) throw new Error();
    goal = readFileSync(opt.goalFile, 'utf8');
  } catch { fail('--goal-file must be a regular file under 32 KiB'); }
} else {
  goal = 'Commit messages:\n' + git('log', '--format=- %s%n%b', `${baseSha}..${head}`).slice(0, LIMITS.context);
}
// SECURITY_CONTEXT.md from the pinned base tip (the policy the merged code must obey) and the pinned head.
// Presence comes from each tree; reads are blob-only, size-checked and quiet (no checkout, filters or stderr).
const treeOf = c => new Set(git('ls-tree', '-r', '-z', '--name-only', c).split('\0').filter(Boolean));
const baseTree = treeOf(baseSha), headTree = treeOf(head);
const quiet = (...a) => execFileSync('git', ['-c', 'core.fsmonitor=false', ...a], { env, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], maxBuffer: 2 * 1024 * 1024 });
const blob = (c, tree, path) => {
  if (!tree.has(path)) return { text: null };
  try {
    const spec = `${c}:${path}`;
    if (quiet('cat-file', '-t', spec).trim() !== 'blob' || Number(quiet('cat-file', '-s', spec)) > 1024 * 1024) return { error: true };
    return { text: quiet('cat-file', 'blob', spec) };
  } catch { return { error: true }; }
};
const mergeBase = git('merge-base', baseSha, head).trim();
const forkTree = treeOf(mergeBase);
const policy = securityContextsFor([...baseTree, ...headTree], files);
const security = policy.selected.map(path => {
  const b = blob(baseSha, baseTree, path), f = blob(mergeBase, forkTree, path), h = blob(head, headTree, path);
  return { path, base: b.text, fork: f.text, head: h.text, error: Boolean(b.error || f.error || h.error) };
});
// CHECKS.md (root): the project's standing pass/fail checks, from the pinned base and head.
// Base tip governs; removals are judged against the merge base; a `Checks-Change:` trailer (the user's approval,
// as with the test guard's `Test-Change:`) anywhere in the range lets this change remove or rewrite checks.
const cb = blob(baseSha, baseTree, 'CHECKS.md'), cf = blob(mergeBase, forkTree, 'CHECKS.md'), ch = blob(head, headTree, 'CHECKS.md');
const CHECKS_TRAILER = /^Checks-Change:\s*\S.{3,}$/im;
const checks = { base: cb.text ?? null, fork: cf.text ?? null, head: ch.text ?? null, baseError: Boolean(cb.error),
  forkError: Boolean(cf.error), headError: Boolean(ch.error), approved: CHECKS_TRAILER.test(git('log', '--format=%B', `${mergeBase}..${head}`)) };
const packet = buildPacket({ security, securityOmitted: policy.omitted, checks,
  base: `${base} (${baseSha.slice(0, 12)})`, head, goal, files,
  stat: git('diff', ...NOHELPERS, '--stat', range),
  diff: git('diff', ...NOHELPERS, '-U3', '--no-color', range),
});
const dir = mkdtempSync(join(tmpdir(), 'megai-review-'));
const packetPath = join(dir, 'packet.md');
writeFileSync(packetPath, packet.text, { mode: 0o600 });
console.log(`packet: ${packetPath} (${packet.text.length} chars, ${files.length} files, ${packet.redacted} redacted lines, ${packet.skipped.length} not shown${packet.securityCount ? `, security context files: ${packet.securityCount}${packet.securityMissing ? ` (${packet.securityMissing} not included, see packet)` : ''}` : ''}${packet.checksPresent ? ', CHECKS.md included' : ''})`);
if (opt.packetOnly) process.exit(0);

const pi = process.env.MEGAI_REVIEW_PI || 'pi';
// The reviewer sees a clean export of the pinned commit, not the live worktree (no untracked or ignored files).
const tree = join(dir, 'tree');
execFileSync('/bin/sh', ['-c', 'mkdir -p "$1" && git -c core.fsmonitor=false archive --format=tar "$2" | tar -x -C "$1"', 'sh', tree, head], { cwd: root, env, stdio: ['ignore', 'ignore', 'pipe'] });
// Project-local .pi from the commit is kept readable but inert; our own .pi/APPEND_SYSTEM.md replaces the
// author's global one (Pi uses the trusted project file instead of the agent-dir file), so no author rules leak in.
if (existsSync(join(tree, '.pi'))) renameSync(join(tree, '.pi'), join(tree, '_pi_from_commit'));
mkdirSync(join(tree, '.pi'), { mode: 0o700 });
writeFileSync(join(tree, '.pi', 'APPEND_SYSTEM.md'), REVIEWER_SYSTEM, { mode: 0o600 });
const isolation = ['--offline', '--approve', '--no-extensions', '--no-skills', '--no-prompt-templates', '--no-context-files', '--no-mcp'];
// The model must exist exactly, checked with the same isolation; never let a fuzzy pattern pick another reviewer.
let listing;
try { listing = execFileSync(pi, [...isolation, '--list-models', opt.model.split(':')[0].split('/')[1]], { cwd: tree, env, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], timeout: 30_000 }); }
catch { fail(`\`${pi} --list-models\` failed`); }
if (!modelListed(listing, opt.model)) fail(`model ${opt.model} is not an exact entry in \`${pi} --list-models\``);
const piArgs = ['-p', '--no-session', ...isolation, '--tools', READ_ONLY_TOOLS, '--model', opt.model, `@${packetPath}`, 'Review this change now, in the required format.'];
const child = spawn(pi, piArgs, { cwd: tree, env, stdio: ['ignore', 'pipe', 'pipe'] });
let out = '', err = '';
child.stdout.on('data', d => { if (out.length < 400_000) out += d; });
child.stderr.on('data', d => { if (err.length < 4000) err += d; });
const timer = setTimeout(() => child.kill('SIGTERM'), opt.timeoutMin * 60_000);
child.on('error', e => fail(`cannot start ${pi}: ${e.message}`));
child.on('close', code => {
  clearTimeout(timer);
  try { rmSync(tree, { recursive: true, force: true }); } catch { /* temp */ }
  const reportPath = join(dir, 'report.md');
  writeFileSync(reportPath, out, { mode: 0o600 });
  const r = parseReport(out, { checksRequired: packet.checksExpected > 0, checksExpected: packet.checksExpected });
  const bySev = ['critical', 'high', 'medium', 'low'].map(s => `${s} ${r.findings.filter(f => f.severity === s).length}`).join(', ');
  console.log(`report: ${reportPath}`);
  console.log(`reviewer: ${opt.model} (fresh session, tools ${READ_ONLY_TOOLS}); base ${base}; head ${head}`);
  console.log(`Risk: ${r.risk ?? '?'}; findings: ${r.findings.length} (${bySev}); verdict: ${r.verdict ?? '?'}`);
  if (packet.checksPresent) console.log(redact(`checks: ${r.checks.pass} pass, ${r.checks.fail} fail, ${r.checks.na} n/a of ${packet.checksExpected}${packet.checksRemoved.length ? `; removed by this change: ${packet.checksRemoved.length}${checks.approved ? ' (approved by Checks-Change)' : ''}` : ''}${r.checks.failed.length ? `; failed: ${r.checks.failed.slice(0, 5).join(' | ')}` : ''}`).text);
  if (code !== 0 || !r.wellFormed) { console.error(`review: reviewer exited ${code}; report ${r.wellFormed ? 'ok' : `malformed (${r.problems.slice(0, 3).join('; ') || 'missing risk, sections or verdict'})`}.`); process.exit(2); }
  if (opt.failOn && atLeast(r.findings, opt.failOn)) process.exit(3);
  // Default answer no: any failed project check blocks the gate, whatever its finding severity.
  if (packet.checksIncomplete) { console.error('review: CHECKS.md was cut or unreadable; the project checks are unverified.'); process.exit(2); }
  // Default answer no: a failed project check blocks the gate, whatever the finding severities. A removed or
  // rewritten check blocks too, unless a commit in the range carries a `Checks-Change: <reason>` trailer (the
  // user's approval, as with the test guard's `Test-Change:`).
  if (opt.failOn && r.checks.fail > 0) process.exit(3);
  if (opt.failOn && packet.checksRemoved.length && !checks.approved) {
    console.error('review: this change removes or rewrites CHECKS.md lines without a `Checks-Change: <reason>` commit trailer.');
    process.exit(3);
  }
  if (opt.failOn && packet.securityIncomplete) { console.error('review: an approved SECURITY_CONTEXT.md was omitted, cut or unreadable; the policy check is unverified.'); process.exit(2); }
  process.exit(0);
});
