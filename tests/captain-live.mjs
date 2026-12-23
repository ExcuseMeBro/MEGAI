// Explicit opt-in only. Uses Pi/default, worker, private Brokan, real reviewer,
// Mac verification and a disposable local Git remote. No production ticket or push.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, symlinkSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { Board } from '../scripts/captain/board.mjs';
import { digest, Queue } from '../scripts/captain/queue.mjs';
import { drain, runtime } from '../scripts/captain/service.mjs';

if (process.argv[2] !== '--run') throw Error('explicit --run required: uses live Pi and worker');
process.umask(0o077);
const parent = join(homedir(), '.megai/private/evidence');
mkdirSync(parent, { recursive: true });
const dir = mkdtempSync(join(parent, 'captain-live-'));
console.log('Evidence:', dir);
const root = join(dir, 'example'), origin = join(dir, 'remote.git'), home = join(dir, 'board');
execFileSync('brokan', ['init', home]);
const board = new Board(home);
await board.call('create_project', { name: 'Captain Trial', slug: 'trial' });
mkdirSync(join(root, 'lib'), { recursive: true });
mkdirSync(join(root, 'tests'));
const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8' }).trim();
git('init', '-q', '-b', 'dev');
git('init', '-q', '--bare', origin);
git('remote', 'add', 'origin', origin);
for (const [name, n] of [['double', 2], ['triple', 3]]) {
  writeFileSync(join(root, 'lib', name + '.mjs'), 'export function ' + name + '(x) { return x; }\n');
  writeFileSync(join(root, 'tests', name + '.test.mjs'),
    "import assert from 'node:assert/strict';\nimport { " + name + " } from '../lib/" + name +
    ".mjs';\nassert.equal(" + name + "(5), " + (n * 5) + ");\n");
}
git('add', '.'); git('commit', '-qm', 'Independent arithmetic acceptance checks');
git('push', '-q', 'origin', 'dev');
const mobile = process.argv[3] === '--ursa';
const project = mobile ? 'trial-api' : 'trial';
let verify = ['node', '--test', 'tests/double.test.mjs', 'tests/triple.test.mjs'];
if (mobile) {
  const suite = join(dir, 'suite.json');
  const coverage = ['sh', '-ec', 'node --test --experimental-test-coverage --test-reporter=lcov --test-reporter-destination="$MEGAI_COVERAGE" tests/*.test.mjs'];
  const json = JSON.stringify([
    { portable: true, coverage: true, image: 'node:24-bookworm-slim', argv: coverage },
    { portable: false, image: 'alpine:3.23', argv: ['sh', '-ec',
      'test -s lib/double.mjs; test -s tests/triple.test.mjs; test ! -e .git; echo "Kiri: isolated tree"'] }
  ]);
  writeFileSync(suite, json, { mode: 0o600 });
  verify = [process.execPath, join(import.meta.dirname, '../scripts/captain/suite.mjs'), suite, digest(json)];
}
const profile = { root, origin: digest(origin), worker: true, scope: ['lib/', 'tests/'], verify };
if (mobile) Object.assign(profile, { board: 'trial', openbot: true });
const q = new Queue(join(dir, '.local/state/megai-captain'));
const goal = 'Fix double(x) = x * 2 and triple(x) = x * 3 for finite JS numbers. Exactly two independent steps: step 0 owns only lib/double.mjs, step 1 owns only lib/triple.mjs. Both have after: []. Existing tests already cover these, do not edit tests. Keep named exports.';
mkdirSync(join(dir, '.config/megai-captain'), { recursive: true, mode: 0o700 });
const file = join(dir, '.config/megai-captain/projects.json');
writeFileSync(file, JSON.stringify({ [project]: profile }), { mode: 0o600 });
const ursa = (...args) => JSON.parse(execFileSync(process.execPath, [
  join(import.meta.dirname, '../scripts/captain/ursa.mjs'), ...args
], { input: args[0] === 'start' ? goal : '', env: { ...process.env, HOME: dir } }));
const id = mobile ? ursa('start', project, 'arithmetic', '--brief').id : q.start(project, goal, undefined, profile);
symlinkSync(join(import.meta.dirname, '../scripts/megai_deliver.py'), join(dir, 'megai-deliver'));
process.env.PATH = dir + ':' + process.env.PATH;
const io = runtime(file, board);
await drain(q, io);
const result = q.status(id);
console.log(JSON.stringify(result));
assert.equal(result.status, 'delivered');
assert.deepEqual(result.tasks.map(t => t.host).sort(), ['mac', 'worker']);
assert.equal(git('rev-parse', 'dev'), result.head);
assert.equal(git('--git-dir', origin, 'rev-parse', 'refs/heads/dev'), result.head);
assert.equal(git('--git-dir', origin, 'branch', '--list', 'main'), '');
assert.equal(git('rev-list', '--count', 'dev'), '2');
assert.equal(git('status', '--porcelain'), '');
assert.equal(git('branch', '--list', 'task/*'), '');
assert.equal(result.review, result.head);
assert.deepEqual(q.pending(), []);
await board.fence(q.load(id), ['review']);
if (mobile) {
  assert.equal(ursa('lookup', project, 'arithmetic').dev, result.head);
  assert.equal(ursa('status', id).card, 'trial#1');
  console.log('PASS Ursa CLI, alias → shared board, pinned suite and dev receipt');
}
console.log('PASS real default Pi on Mac + Worker, Brokan, independent review, Factory suite, one dev commit, cleanup');
