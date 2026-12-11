#!/usr/bin/env node
// Independent change review: builds a bounded packet from `git diff <base>...HEAD` and runs
// a fresh, read-only Pi reviewer on it. Usage (from the task worktree root):
//   node review.mjs [--base REF] [--model provider/id[:thinking]] [--goal-file PATH]
//                   [--fail-on low|medium|high|critical] [--packet-only] [--timeout-min N] [--impact auto|off]
// Exit codes: 0 report written, 2 usage/setup error, malformed report or cut/unreadable CHECKS.md,
// 3 with --fail-on: a finding at that level, a FAIL project check or a check removed from CHECKS.md.
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { rmSync } from 'node:fs';
import { chmodSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { reviewModel, LIMITS, READ_ONLY_TOOLS, REVIEWER_SYSTEM, atLeast, awakeClock, buildPacket, goChanges, modelListed, parseReport, redact, providerUnavailable, retryAfterSleep, securityContextsFor, validModel, validRef } from './review-core.mjs';

const fail = msg => { console.error(`review: ${msg}`); process.exit(2); };
const args = process.argv.slice(2);
const opt = { base: null, model: null, goalFile: null, failOn: null, packetOnly: false, timeoutMin: 15, impact: 'auto', fallbackModel: 'off' };
for (let i = 0; i < args.length; i++) {
  const a = args[i], v = () => args[++i] ?? fail(`${a} needs a value`);
  if (a === '--base') opt.base = v();
  else if (a === '--model') opt.model = v();
  else if (a === '--goal-file') opt.goalFile = v();
  else if (a === '--fail-on') opt.failOn = v();
  else if (a === '--packet-only') opt.packetOnly = true;
  else if (a === '--timeout-min') opt.timeoutMin = Number(v());
  else if (a === '--impact') opt.impact = v();
  else if (a === '--fallback-model') opt.fallbackModel = v();
  else fail(`unknown argument ${a}`);
}
if (opt.model === null && !opt.packetOnly) {
  let settings;
  if (process.env.PI_PROVIDER == null && process.env.PI_MODEL == null) {
    const dir = process.env.PI_CODING_AGENT_DIR || join(homedir(), '.pi', 'agent');
    try { settings = JSON.parse(readFileSync(join(dir, 'settings.json'), 'utf8')); }
    catch { fail('cannot read Pi defaults; pass --model provider/id[:thinking]'); }
  }
  opt.model = reviewModel(process.env, settings ?? {});
  if (!opt.model) fail('no Pi model selected; pass --model provider/id[:thinking]');
}
if (opt.model !== null && !validModel(opt.model)) fail('invalid --model (use provider/id or provider/id:thinking)');
if (opt.fallbackModel !== 'off' && !validModel(opt.fallbackModel)) fail('invalid --fallback-model (provider/id[:thinking] or off)');
if (opt.failOn && !['low', 'medium', 'high', 'critical'].includes(opt.failOn)) fail('invalid --fail-on');
if (!(opt.timeoutMin >= 1 && opt.timeoutMin <= 60)) fail('--timeout-min must be 1..60');
if (!['auto', 'off'].includes(opt.impact)) fail('--impact must be auto or off');

const env = { ...process.env };
for (const k of ['GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR']) delete env[k];
env.GIT_OPTIONAL_LOCKS = '0';
env.GIT_NO_LAZY_FETCH = '1'; // a partial clone must not contact its promisor remote while we read
// Never let an uncaught error print captured Git output (it may hold unredacted diff text).
process.on('uncaughtException', e => { console.error(`review: ${String(e?.message ?? e).split('\n')[0].slice(0, 200)}`); process.exit(2); });
// Every setup subprocess has a deadline: a stalled Git or tar (slow volume, lock) ends the review with exit 4
// and a clear message instead of hanging before the reviewer timer starts (megai#1790). Checked before any
// caller's try/catch can mistake the timeout for an ordinary "no".
const SETUP_MS = Number(process.env.MEGAI_REVIEW_SETUP_TIMEOUT_MS) || 120_000;
let setupDir = null;
const setupRun = (cmd, args, opts, what) => {
  try { return execFileSync(cmd, args, { ...opts, timeout: SETUP_MS, killSignal: 'SIGKILL' }); }
  catch (e) {
    if (e?.code === 'ETIMEDOUT' || e?.signal === 'SIGKILL') {
      console.error(`review: setup timed out after ${SETUP_MS / 1000}s (${what}); no verdict.`);
      if (setupDir) { try { rmSync(setupDir, { recursive: true, force: true }); } catch { /* temp */ } }
      process.exit(4);
    }
    throw e;
  }
};
// No repo-configured helpers (external diff, textconv, fsmonitor) run while building the packet.
const git = (...a) => setupRun('git', ['-c', 'core.fsmonitor=false', '-c', 'diff.external=', ...a], { env, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 }, `git ${a[0]}`);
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
const quiet = (...a) => setupRun('git', ['-c', 'core.fsmonitor=false', ...a], { env, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], maxBuffer: 2 * 1024 * 1024 }, `git ${a[0]}`);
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
const dir = mkdtempSync(join(tmpdir(), 'megai-review-'));
setupDir = dir;
// The reviewer (and megai-blast) see a clean export of the pinned commit, not the live worktree (no untracked or ignored files).
const tree = join(dir, 'tree');
// Two bounded steps (no shell pipeline whose halves could outlive a timeout).
const tarPath = join(dir, 'head.tar');
setupRun('git', ['-c', 'core.fsmonitor=false', 'archive', '--format=tar', '-o', tarPath, head], { cwd: root, env, stdio: ['ignore', 'ignore', 'pipe'] }, 'git archive');
mkdirSync(tree, { recursive: true });
setupRun('tar', ['-x', '-C', tree, '-f', tarPath], { env, stdio: ['ignore', 'ignore', 'pipe'] }, 'tar -x');
rmSync(tarPath, { force: true });
setupDir = null;
// Informational only: an unexpected error (disk full, permissions) becomes "unavailable", never a failed review.
let impact;
try { impact = computeImpact(); } catch (e) { impact = { unavailable: `impact failed: ${String(e?.message ?? e).split('\n')[0].slice(0, 160)}` }; }
const packet = buildPacket({ security, securityOmitted: policy.omitted, checks, impact,
  base: `${base} (${baseSha.slice(0, 12)})`, head, goal, files,
  stat: git('diff', ...NOHELPERS, '--stat', range),
  diff: git('diff', ...NOHELPERS, '-U3', '--no-color', range),
});
const packetPath = join(dir, 'packet.md');
writeFileSync(packetPath, packet.text, { mode: 0o600 });
console.log(`packet: ${packetPath} (${packet.text.length} chars, ${files.length} files, ${packet.redacted} redacted lines, ${packet.skipped.length} not shown${packet.securityCount ? `, security context files: ${packet.securityCount}${packet.securityMissing ? ` (${packet.securityMissing} not included, see packet)` : ''}` : ''}${packet.checksPresent ? ', CHECKS.md included' : ''})`);
console.log(`impact: ${impact == null ? (opt.impact === 'off' ? 'off' : 'not a Go change') : impact.text ? `included (${impact.text.length} chars, ${impact.seconds.toFixed(1)}s)` : `unavailable (${redact(impact.unavailable).text.slice(0, 200)})`}`);
if (opt.packetOnly) { try { rmSync(tree, { recursive: true, force: true }); } catch { /* temp */ } process.exit(0); }

const pi = process.env.MEGAI_REVIEW_PI || 'pi';
// Project-local .pi from the commit is kept readable but inert; our own .pi/APPEND_SYSTEM.md replaces the
// author's global one (Pi uses the trusted project file instead of the agent-dir file), so no author rules leak in.
if (existsSync(join(tree, '.pi'))) renameSync(join(tree, '.pi'), join(tree, '_pi_from_commit'));
mkdirSync(join(tree, '.pi'), { mode: 0o700 });
writeFileSync(join(tree, '.pi', 'APPEND_SYSTEM.md'), REVIEWER_SYSTEM, { mode: 0o600 });
const isolation = ['--offline', '--approve', '--no-extensions', '--no-skills', '--no-prompt-templates', '--no-context-files', '--no-mcp'];
// The model must exist exactly, checked with the same isolation; never let a fuzzy pattern pick another reviewer.
const listed = model => {
  try { return modelListed(execFileSync(pi, [...isolation, '--list-models', model.split(':')[0].split('/')[1]], { cwd: tree, env, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], timeout: 30_000 }), model); }
  catch { return null; }
};
const primaryListed = listed(opt.model);
if (primaryListed === null) fail(`\`${pi} --list-models\` failed`);
// Pi lists only models it can use, so a primary without a login is missing here. Then the named fallback
// (exact entry, never a fuzzy match) reviews instead, and the output says so (megai#1790).
if (!primaryListed) {
  const fb = opt.fallbackModel !== 'off' && opt.fallbackModel !== opt.model && listed(opt.fallbackModel) ? opt.fallbackModel : null;
  if (!fb) fail(`model ${opt.model} is not an exact entry in \`${pi} --list-models\` (not logged in?) and no listed fallback`);
  console.log(`reviewer: ${opt.model} not available in \`${pi} --list-models\` (not logged in?); using ${fb}`);
  opt.model = fb;
}
const piArgs = model => ['-p', '--no-session', ...isolation, '--tools', READ_ONLY_TOOLS, '--model', model, `@${packetPath}`, 'Review this change now, in the required format.'];
// Timeout counts awake time; a reviewer the timer stopped after the Mac slept (its model
// connection is usually dead by then) gets one fresh attempt (megai#1731). A timed-out final
// attempt always fails the review.
// Test-only overrides (positive integers, ms): MEGAI_REVIEW_MINUTE_MS is the length of one --timeout-min
// minute (the deadline still comes from --timeout-min),
// MEGAI_REVIEW_TICK_MS and MEGAI_REVIEW_KILL_GRACE_MS shrink the timer tick and the kill/pipe grace.
const envMs = (name, dflt) => {
  const raw = process.env[name];
  if (raw === undefined || raw === '') return dflt;
  if (!/^[1-9][0-9]{0,9}$/.test(raw)) fail(`${name} must be a positive integer (milliseconds)`);
  return Number(raw);
};
const TICK_MS = envMs('MEGAI_REVIEW_TICK_MS', 5_000);
const KILL_GRACE_MS = envMs('MEGAI_REVIEW_KILL_GRACE_MS', 15_000);
const TIMEOUT_MS = opt.timeoutMin * envMs('MEGAI_REVIEW_MINUTE_MS', 60_000);
function runReviewer(model) {
  return new Promise(resolve => {
    // Same process group as this wrapper, so Factory's group stop reaches the reviewer too.
    const child = spawn(pi, piArgs(model), { cwd: tree, env, stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    let timedOut = false;
    let sleptAtTimeout = 0;
    child.stdout.on('data', d => { if (out.length < 400_000) out += d; });
    child.stderr.on('data', d => { err = (err + d).slice(-4000); });   // drained; the tail explains a failure
    const clock = awakeClock();
    let exited = false;
    let exitCode = null;
    // A descendant that outlives the reviewer can hold the pipes open; after a timeout, never wait for it.
    const abandonPipes = () => setTimeout(() => { child.stdout.destroy(); child.stderr.destroy(); finish(exitCode); }, KILL_GRACE_MS).unref();
    const timer = setInterval(() => {
      if (timedOut || clock.tick() < TIMEOUT_MS) return;
      timedOut = true;
      sleptAtTimeout = clock.sleptMs;   // a sleep during shutdown does not earn a retry
      if (exited) { abandonPipes(); return; }
      child.kill('SIGTERM');
      setTimeout(() => child.kill('SIGKILL'), KILL_GRACE_MS).unref();
    }, TICK_MS);
    child.on('error', e => fail(`cannot start ${pi}: ${e.message}`));
    let done = false;
    const finish = code => {
      if (done) return;
      done = true;
      clearInterval(timer);
      resolve({ code, out, err, timedOut, sleptMs: sleptAtTimeout });
    };
    child.on('close', finish);
    child.on('exit', code => {
      exited = true;
      exitCode = code;
      if (timedOut) abandonPipes();
    });
  });
}
let attempt = 1;
let model = opt.model;
let run = await runReviewer(model);
while (retryAfterSleep({ ...run, attempt })) {
  console.log(`reviewer: stopped by the timeout after the Mac slept ${Math.round(run.sleptMs / 60_000)} min; starting one fresh attempt`);
  attempt += 1;
  run = await runReviewer(model);
}
// Only a caller-named fallback may receive the packet after a provider refusal.
const unavailable = run.timedOut ? null : providerUnavailable(run.code, run.err);
if (unavailable) {
  const fallback = opt.fallbackModel !== 'off' && opt.fallbackModel !== model && listed(opt.fallbackModel) ? opt.fallbackModel : null;
  console.log(`reviewer: ${model} unavailable (${unavailable})${fallback ? `; one attempt with ${fallback}` : '; no fallback model'}`);
  if (fallback) { model = fallback; run = await runReviewer(model); }
}
{
  const { code, out } = run;
  try { rmSync(tree, { recursive: true, force: true }); } catch { /* temp */ }
  const reportPath = join(dir, 'report.md');
  writeFileSync(reportPath, out, { mode: 0o600 });
  const r = parseReport(out, { checksRequired: packet.checksExpected > 0, checksExpected: packet.checksExpected });
  const bySev = ['critical', 'high', 'medium', 'low'].map(s => `${s} ${r.findings.filter(f => f.severity === s).length}`).join(', ');
  console.log(`report: ${reportPath}`);
  console.log(`reviewer: ${model} (fresh session, tools ${READ_ONLY_TOOLS}); base ${base}; head ${head}`);
  console.log(`Risk: ${r.risk ?? '?'}; findings: ${r.findings.length} (${bySev}); verdict: ${r.verdict ?? '?'}`);
  if (packet.checksPresent) console.log(redact(`checks: ${r.checks.pass} pass, ${r.checks.fail} fail, ${r.checks.na} n/a of ${packet.checksExpected}${packet.checksRemoved.length ? `; removed by this change: ${packet.checksRemoved.length}${checks.approved ? ' (approved by Checks-Change)' : ''}` : ''}${r.checks.failed.length ? `; failed: ${r.checks.failed.slice(0, 5).join(' | ')}` : ''}`).text);
  // Exit 4: the reviewer ran out of time on its last attempt; callers must not start another one.
  if (run.timedOut) { console.error(`review: reviewer timed out after ${TIMEOUT_MS % 60_000 === 0 ? `${TIMEOUT_MS / 60_000} min` : `${TIMEOUT_MS / 1000}s`} of awake time${attempt > 1 ? ' on its fresh attempt after a sleep' : ''}; no verdict.`); process.exit(4); }
  if (code !== 0 && run.err.trim()) console.error(redact(`reviewer stderr: ${run.err.trim().split('\n').slice(-2).join(' | ').slice(0, 300)}`).text);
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
}

// Impact: megai-blast (blast/, Go + golang.org/x/tools) maps changed Go functions to the routes, mains and
// package inits that reach them, as data for the reviewer. Informational: any failure becomes a one-line
// "unavailable" note and never fails the review. Offline only: no module or toolchain downloads, no cgo.
function computeImpact() {
  if (opt.impact === 'off' || !headTree.has('go.mod')) return null;
  const goFiles = files.filter(f => f.endsWith('.go') && !f.endsWith('_test.go') && headTree.has(f));
  if (!goFiles.length) return null;
  // Only what Go needs: provider keys and other secrets in this process's environment never reach go or the
  // compiler, and no GOFLAGS/-toolexec or proxy settings from the caller apply.
  const keep = ['PATH', 'HOME', 'USER', 'LOGNAME', 'TMPDIR', 'LANG', 'LC_ALL', 'GOROOT', 'GOPATH', 'GOMODCACHE', 'GOCACHE', 'GOENV'];
  const offline = Object.fromEntries(keep.filter(k => env[k] !== undefined).map(k => [k, env[k]]));
  Object.assign(offline, { GOPROXY: 'off', GOFLAGS: '-mod=readonly', GOWORK: 'off', GOTOOLCHAIN: 'local', CGO_ENABLED: '0', GOMEMLIMIT: '1GiB' });
  const bin = blastBinary(offline);
  if (bin.error) return { unavailable: bin.error };
  // Fixed prefixes: a repo's diff.noprefix or mnemonicPrefix must not hide the "+++ b/" file lines.
  const changes = goChanges(git('-c', 'core.quotePath=false', 'diff', ...NOHELPERS, '--no-renames', '--src-prefix=a/', '--dst-prefix=b/', '-U0', '--no-color', range));
  const changesPath = join(dir, 'changes.json');
  writeFileSync(changesPath, JSON.stringify(changes), { mode: 0o600 });
  const started = Date.now();
  const timeout = Number(process.env.MEGAI_BLAST_TIMEOUT_MS) || 90_000;
  const r = spawnSync(bin.path, ['--dir', tree, '--changes', changesPath, '--max-chars', String(LIMITS.impact), '--load-timeout', `${Math.max(1, Math.floor(timeout * 0.85))}ms`],
    { cwd: tree, env: offline, encoding: 'utf8', timeout, killSignal: 'SIGKILL', maxBuffer: 4 * 1024 * 1024, stdio: ['ignore', 'pipe', 'pipe'] });
  const seconds = (Date.now() - started) / 1000;
  if (r.error?.code === 'ETIMEDOUT' || r.signal) return { unavailable: `megai-blast stopped after ${timeout / 1000}s` };
  if (r.status === 4) return { unavailable: String(r.stderr || '').trim().split('\n')[0].replace(/^megai-blast: /, '').slice(0, 200) };
  if (r.status !== 0 || !r.stdout.trim()) return { unavailable: `megai-blast exited ${r.status}: ${String(r.stderr || '').trim().split('\n')[0].slice(0, 160)}` };
  return { text: r.stdout, seconds };
}

// The binary is cached per source hash; a missing one is built once with the local toolchain and module cache.
function blastBinary(offline) {
  const src = join(dirname(fileURLToPath(import.meta.url)), 'blast');
  let hash;
  try {
    const h = createHash('sha256');
    for (const f of ['main.go', 'go.mod', 'go.sum']) h.update(f + '\0').update(readFileSync(join(src, f)));
    hash = h.digest('hex').slice(0, 16);
  } catch { return { error: 'blast source missing' }; }
  const cache = process.env.MEGAI_CACHE_DIR || join(homedir(), '.cache', 'megai');
  const path = join(cache, `megai-blast-${hash}`);
  // Execute only a binary in a folder this user owns that nobody else can write to.
  const safe = p => { try { const st = lstatSync(p); return st.uid === process.getuid() && (st.mode & 0o022) === 0; } catch { return false; } };
  if (existsSync(cache) && !safe(cache)) return { error: `${cache} is not owned by this user or is group/world-writable` };
  if (existsSync(path)) {
    const st = lstatSync(path);
    if (!st.isFile() || st.uid !== process.getuid()) return { error: `${path} is not a file owned by this user` };
    // Our own file built under a loose umask (0775): tighten it instead of refusing it forever.
    if (st.mode & 0o022) { try { chmodSync(path, 0o755); } catch { return { error: `${path} is group/world-writable (mode ${(st.mode & 0o777).toString(8)})` }; } }
    return { path };
  }
  const go = spawnSync('go', ['version'], { env: offline, encoding: 'utf8', timeout: 10_000, stdio: ['ignore', 'pipe', 'ignore'] });
  if (go.status !== 0) return { error: 'no Go toolchain on PATH' };
  try { mkdirSync(cache, { recursive: true, mode: 0o700 }); } catch { return { error: `cannot create ${cache}` }; }
  const tmp = `${path}.tmp-${process.pid}`;
  const b = spawnSync('go', ['build', '-trimpath', '-o', tmp, '.'], { cwd: src, env: offline, encoding: 'utf8', timeout: 180_000, stdio: ['ignore', 'ignore', 'pipe'] });
  if (b.status !== 0) { try { rmSync(tmp, { force: true }); } catch { /* temp */ } return { error: `build failed offline (run the snapshot install step once): ${String(b.stderr || '').trim().split('\n')[0].slice(0, 120)}` }; }
  try { chmodSync(tmp, 0o755); renameSync(tmp, path); } catch (e) { return { error: `cannot store the build: ${e.code ?? e.message}` }; }
  return { path };
}
