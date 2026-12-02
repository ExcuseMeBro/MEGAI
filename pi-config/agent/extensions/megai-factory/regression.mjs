// A task the user sent back with feedback needs a regression test: the delivered change must
// add or change an assertion in a test file, or a commit must carry the recorded exemption
// `Regression-Test: none - <reason>`. Factory checks candidates before the review and publishes
// the same check to megai-test-guard, which applies it to the dev push. Pure parsing plus Git
// reads; the only writes are the per-project list of tasks that still owe a test.
import { execFileSync } from 'node:child_process';
import { mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { feedback } from './lessons.mjs';

export const REGRESSION_GATE = Symbol.for('megai.regression-gate');
export const TRAILER = /^Regression-Test:[ \t]*none[ \t]*[-–—:][ \t]*(\S.{9,})$/im;
const MAX_DIFF = 64 * 1024 * 1024; // Same budget as Factory's patchId.
const SLUG = /^[a-z0-9][a-z0-9_-]{0,63}$/;

// Same definitions as megai-test-guard; tests/pi-factory-regression.test.mjs fails if they drift.
export const TEST_PATH = /(?:^|\/)(?:tests?|__tests__|specs?|integration_tests|androidTest|testFixtures)\/|(?:^|\/)test_[^/]+\.py$|[._-](?:test|spec)s?\.[cm]?[jt]sx?$|_test\.(?:go|py|rb|exs?|dart)$|_spec\.rb$|Tests?\.(?:java|kt|swift|cs|scala)$|(?:^|\/)conftest\.py$/i;
export const DOC_PATH = /\.(?:md|mdx|markdown|rst|adoc|txt)$/i;
export const ASSERTION = /\b(?:assert\w*|expect\s*\(|XCTAssert\w*|require\.\w+\(|t\.(?:Error|Errorf|Fatal|Fatalf)\(|should\.|\.to(?:Be|Equal|Match|Throw|Have)\w*\()/;
const COMMENT = /^\s*(?:\/\/|#|\*|\/\*|--|<!--)/;
// Imports are not assertions, although they often name one ("import assert from …").
const IMPORT = /^\s*(?:import\b|from\s+\S+\s+import\b|(?:const|let|var)\b.*\brequire\s*\(|use\s)/;
const check = (line) => ASSERTION.test(line) && !COMMENT.test(line) && !IMPORT.test(line);

/** Test files in a `git diff -U0` whose assertions were added or changed (moved lines do not count). */
export function strengthened(diff) {
  const added = [], removed = new Map();
  let path = '', inHunk = false;
  for (const line of String(diff).split('\n')) {
    if (line.startsWith('diff --git ')) { path = / b\/(.+)$/.exec(line)?.[1] ?? ''; inHunk = false; continue; }
    if (line.startsWith('@@')) { inHunk = true; continue; }
    if (!inHunk || !TEST_PATH.test(path) || DOC_PATH.test(path)) continue;
    const text = line.slice(1).trim();
    if (!check(text)) continue;
    if (line.startsWith('+')) added.push({ path, text });
    else if (line.startsWith('-')) removed.set(text, (removed.get(text) ?? 0) + 1);
  }
  const files = new Set();
  for (const { path: file, text } of added) {
    const left = removed.get(text) ?? 0;
    if (left) { removed.set(text, left - 1); continue; }
    files.add(file);
  }
  return [...files];
}

function git(dir, args) {
  return execFileSync('git', ['-C', dir, '-c', 'core.fsmonitor=false', '-c', 'core.quotePath=false', ...args], {
    encoding: 'utf8', timeout: 30_000, maxBuffer: MAX_DIFF, stdio: ['ignore', 'pipe', 'ignore'],
    env: { ...process.env, GIT_TERMINAL_PROMPT: '0', GIT_OPTIONAL_LOCKS: '0' },
  });
}

/** What covers the change `base...head` (merge-base to head). Throws when Git cannot read it. */
export function coverage(dir, base, head) {
  const files = strengthened(git(dir, ['diff', '--no-color', '--no-ext-diff', '--no-textconv', '--no-renames', '--src-prefix=a/', '--dst-prefix=b/', '-U0', `${base}...${head}`]));
  if (files.length) return { files };
  const reason = TRAILER.exec(git(dir, ['log', '--format=%B', `${base}..${head}`]))?.[1].trim();
  return reason ? { files, exempt: reason.slice(0, 300) } : { files };
}

export const covered = (result) => result.files.length > 0 || Boolean(result.exempt);

export const MISSING = 'the task came back with the user\'s feedback, but the change adds or changes no assertion in a test file and no commit has a `Regression-Test: none - <reason>` trailer';

/** Publish this run's requirement to megai-test-guard; undefined when the current task owes none. */
export function setRegression(gate) {
  if (gate) globalThis[REGRESSION_GATE] = gate;
  else delete globalThis[REGRESSION_GATE];
}

/** Remove the requirement only when it is this run's own. */
export function clearRegression(gate) {
  if (gate && globalThis[REGRESSION_GATE] === gate) delete globalThis[REGRESSION_GATE];
}

export function owedPath(agentDir, project) {
  if (!SLUG.test(project)) throw new Error('Invalid project slug.');
  return join(agentDir, 'factory-regression', `${project}.json`);
}

/** Tasks that owe a test as {task id: newest feedback comment id}. A damaged file is an error. */
export async function readOwed(agentDir, project) {
  let raw;
  try { raw = await readFile(owedPath(agentDir, project), 'utf8'); }
  catch (error) { if (error?.code === 'ENOENT') return {}; throw error; }
  const value = JSON.parse(raw);
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Invalid regression list.');
  return value;
}

async function save(agentDir, project, owed) {
  const path = owedPath(agentDir, project);
  await mkdir(join(agentDir, 'factory-regression'), { recursive: true, mode: 0o700 });
  const temp = `${path}.${process.pid}.tmp`;
  await writeFile(temp, `${JSON.stringify(owed, null, 2)}\n`, { mode: 0o600 });
  await rename(temp, path);
}

/**
 * Whether the task owes a regression test. New feedback is recorded, so the requirement
 * outlives a pause and the agent's own notes until a checked change is handed off.
 */
export async function recordOwed(agentDir, project, id, list) {
  const owed = await readOwed(agentDir, project);
  const newest = feedback(list).pending.at(-1)?.id;
  if (newest === undefined) return owed[id] !== undefined;
  if (owed[id] !== newest) await save(agentDir, project, { ...owed, [id]: newest });
  return true;
}

export async function settleOwed(agentDir, project, id) {
  const { [id]: settled, ...rest } = await readOwed(agentDir, project);
  if (settled !== undefined) await save(agentDir, project, rest);
}
