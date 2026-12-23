import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { Project } from '../scripts/captain/project.mjs';
import { drain } from '../scripts/captain/service.mjs';
import { launchSpec, registerPrompt } from '../scripts/captain/install.mjs';

test('Pi sees the chat command once despite the installed !** filter, without an extension', t => {
  const dir = temp(t);
  const settings = { prompts: ['!**', '+prompts/mdev.md'] };
  const prompt = join(import.meta.dirname, '../scripts/captain/captain.md');
  registerPrompt(settings, prompt);
  registerPrompt(settings, prompt);
  writeFileSync(join(dir, 'settings.json'), JSON.stringify(settings));
  const transcript = execFileSync('pi', ['--agent-dir', dir, '--offline', '--no-session', '--no-mcp',
    '--no-extensions', '--mode', 'rpc'], { cwd: dir, stdio: ['pipe', 'pipe', 'pipe'], encoding: 'utf8',
      timeout: 20000, input: '{"id":"commands","type":"get_commands"}\n' });
  const result = transcript.trim().split('\n').map(row => JSON.parse(row)).find(row => row.id === 'commands');
  assert.equal(result.data.commands.filter(c => c.name === 'captain').length, 1);
});

test('launchd owns an on-demand locked consumer, not a network daemon or timer loop', () => {
  const spec = launchSpec('/Users/Owner Name', '/opt/local/bin/node');
  assert.equal(spec.ProgramArguments[0], '/usr/bin/lockf');
  assert.equal(spec.ProgramArguments.at(-1), '/Users/Owner Name/.local/share/megai-captain/current/consume.mjs');
  assert.deepEqual(spec.QueueDirectories, ['/Users/Owner Name/.local/state/megai-captain/wake']);
  assert.equal(spec.EnvironmentVariables.PI_CODING_AGENT, 'true');
  assert.ok(spec.EnvironmentVariables.PATH.split(':').includes('/Users/Owner Name/.kiri/bin'));
  assert.deepEqual(Object.keys(spec.EnvironmentVariables).sort(), ['HOME', 'PATH', 'PI_CODING_AGENT']);
  assert.ok(!spec.KeepAlive && !spec.Sockets);
});
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { capacity, pi as invokePi, run } from '../scripts/captain/process.mjs';
import { Queue, digest } from '../scripts/captain/queue.mjs';
import { Board } from '../scripts/captain/board.mjs';
import { execFileSync, spawnSync } from 'node:child_process';

test('Mac board: recover a lost create receipt, reject drift, deliver once, never close the card', async t => {
  const dir = temp(t), home = join(dir, 'board');
  execFileSync('brokan', ['init', home]);
  const board = new Board(home);
  await board.call('create_project', { name: 'Demo', slug: 'demo' });
  const job = { id: '7'.repeat(24), project: 'demo', plan, goal: 'Two files' };
  let snapshot;
  const save = () => { snapshot = structuredClone(job); };
  await board.begin(job, save);
  assert.equal(job.card, 'demo#1');
  const lost = { ...snapshot, card: undefined };
  await board.begin(lost, () => {});
  assert.equal(lost.card, job.card);
  await board.call('update_task', { id: job.card, status: 'todo' });
  await assert.rejects(board.fence(job), /changed/);
  await board.call('update_task', { id: job.card, status: 'doing' });
  job.head = '0'.repeat(40);
  await board.finish(job);
  await board.finish(job);
  const task = await board.call('get_task', { id: job.card });
  assert.match(task, /status: review,/);
  assert.equal(task.split(job.head).length, 2);

  const other = { id: '9'.repeat(24), project: 'demo', plan, goal: 'Keep the user decision', head: job.head };
  await board.begin(other, () => {});
  const note = board.note.bind(board);
  board.note = async (...args) => {
    await note(...args);
    await board.call('update_task', { id: other.card, status: 'todo' });
  };
  await assert.rejects(board.finish(other), /changed/);
  assert.match(await board.call('get_task', { id: other.card }), /status: todo,/);
});
import { validatePlan, edit, schedule } from '../scripts/captain/engine.mjs';

const plan = [
  { name: 'left', after: [], files: ['lib/a.mjs'], read: [] },
  { name: 'right', after: [], files: ['lib/b.mjs'], read: [] },
  { name: 'test', after: [0, 1], files: ['tests/result.test.mjs'], read: ['lib/a.mjs'] }
];
const scope = ['lib/', 'tests/'];

test('repo aliases route to one authorized board; local jobs never invent a board', async t => {
  const home = join(temp(t), 'board');
  execFileSync('brokan', ['init', home]);
  const board = new Board(home);
  await board.call('create_project', { slug: 'shared', name: 'Shared' });
  const f = fixture(t);
  f.io.board = board;
  f.io.projects.demo.board = 'shared';
  await drain(f.q, f.io);
  assert.equal(f.q.status(f.id).card, 'shared#1');
  assert.equal(f.q.status(f.id).status, 'delivered');
  const lost = { ...f.q.load(f.id), card: undefined };
  await board.call('update_task', { id: 'shared#1', status: 'doing' });
  await board.begin(lost, () => {});
  assert.equal(lost.card, 'shared#1');
  await assert.rejects(board.fence({ ...lost, board: 'different' }));
  const g = fixture(t);
  g.io.projects.demo.board = null;
  g.io.board = board;
  board.call = () => assert.fail('boardless job must not touch Brokan');
  await drain(g.q, g.io);
  assert.equal(g.q.status(g.id).status, 'delivered');
  assert.equal(g.q.status(g.id).card, undefined);
  assert.ok(g.q.load(g.id).brief.includes('Two files'));
  assert.deepEqual(g.calls.slice(-2), ['push', 'cleanup']);
});

test('two CLI clients see one durable queue, unknown projects never schedule a goal', t => {
  const dir = temp(t);
  const cli = (...args) => JSON.parse(execFileSync(process.execPath,
    [join(import.meta.dirname, '../scripts/captain/main.mjs'), ...args], {
      env: { ...process.env, HOME: dir }, stdio: ['ignore', 'pipe', 'pipe'], encoding: 'utf8'
    }));
  const config = join(dir, '.config/megai-captain');
  mkdirSync(config, { recursive: true, mode: 0o700 });
  writeFileSync(join(config, 'projects.json'), JSON.stringify({ demo: {
    root: dir, scope, origin: '1'.repeat(64), verify: ['node', '--test'], worker: false
  } }), { mode: 0o600 });
  assert.deepEqual(cli('list'), []);
  assert.throws(() => cli('start', 'other', 'goal'));
  const child = (...args) => spawnSync(process.execPath,
    [join(import.meta.dirname, '../scripts/captain/main.mjs'), ...args], {
      env: { ...process.env, HOME: dir, MEGAI_FACTORY_PREP_WORKER: '1' }, encoding: 'utf8'
    });
  assert.match(child('start', 'demo', 'prep').stderr, /active session gate/);
  assert.match(child('resume', 'f'.repeat(24)).stderr, /active session gate/);
  const a = cli('start', 'demo', 'a goal');
  assert.equal(cli('status', a.id).goal, 'a goal');
  assert.equal(cli('pause', a.id).control, 'pause');
  assert.equal(cli('list').length, 1);
  const text = "Don't lose `quotes`, $(), ' or ; on T3";
  const encoded = encodeURIComponent('start demo ' + text).replace(/'/g, '%27');
  assert.equal(cli('request', encoded).goal, text);
  assert.throws(() => cli('request', 'list%20extra'));
});

function fixture(t) {
  const dir = temp(t), q = new Queue(dir), id = q.start('demo', 'Two files');
  const calls = [];
  let landed = false;
  const git = {
    base: async () => 'a'.repeat(40), manifest: async () => [], sources: async () => ({}),
    current: async () => {}, candidate: async () => 'b'.repeat(40),
    review: async () => 'b'.repeat(40), deliver: async () => { calls.push('push'); landed = true; },
    landed: async () => landed, cleanup: async () => { calls.push('cleanup'); }
  };
  const io = {
    projects: { demo: { scope, worker: true } }, profiles() { return this.projects; }, project: () => git,
    model: () => 'pi/default:high', capacity: async () => ({ mac: 1, worker: 1 }),
    pi: async (_, host, prompt, { task }) => {
      if (!task) return { tasks: plan };
      calls.push(host + ':' + task.name);
      return { edits: [{ path: task.files[0], before: '', after: 'text' }] };
    },
    board: {
      begin: async j => { j.card = 'demo#1'; }, note: async () => {}, fence: async () => {},
      finish: async () => { calls.push('board'); }
    }
  };
  return { dir, q, id, calls, git, io };
}

test('restart resumes only unfinished steps; lost acknowledgement after push is reconciled, not replayed', async t => {
  const { dir, q, id, calls, git, io } = fixture(t);
  const pi = io.pi;
  io.pi = async (...args) => {
    if (args[1] === 'worker') throw Error('offline');
    return pi(...args);
  };
  await drain(q, io);
  assert.equal(q.status(id).status, 'blocked');
  assert.deepEqual(calls, ['mac:left']);
  io.pi = pi;
  const deliver = git.deliver;
  git.deliver = async () => { await deliver(); throw Error('connection lost'); };
  q.control(id, 'resume');
  await drain(new Queue(dir), io);
  assert.equal(q.status(id).status, 'delivered');
  assert.deepEqual(calls, ['mac:left', 'mac:right', 'mac:test', 'push', 'cleanup', 'board']);
  assert.deepEqual(q.pending(), []);
});

test('an old wake cannot retry a rejected review; cancelling after the last preflight wins', async t => {
  const { q, id, git, io, calls } = fixture(t);
  let reviews = 0;
  git.review = async () => { reviews++; throw Error('not approved'); };
  await drain(q, io);
  q.signal(id); // process died before acknowledging an old ticket
  await drain(q, io);
  assert.equal(reviews, 1);
  assert.equal(q.status(id).status, 'blocked');
  q.control(id, 'resume');
  git.review = async () => 'b'.repeat(40);
  git.current = async () => { q.control(id, 'cancel'); };
  await drain(q, io);
  assert.equal(q.status(id).status, 'cancelled');
  assert.ok(!calls.includes('push'));
});

test('a changed project profile cannot redirect an already queued request', async t => {
  const { dir, io, calls } = fixture(t);
  const q = new Queue(join(dir, 'second'));
  const id = q.start('demo', 'Goal', undefined, io.projects.demo);
  io.projects.demo.scope = ['docs/'];
  await drain(q, io);
  assert.match(q.status(id).reason, /policy changed/);
  assert.deepEqual(calls, []);
});

test('capacity, pause/resume and cancellation fence the final push', async t => {
  const { q, id, calls, git, io } = fixture(t);
  const available = io.capacity;
  io.capacity = async () => ({ mac: 0, worker: 0 });
  await drain(q, io);
  assert.equal(q.status(id).status, 'waiting');
  assert.deepEqual(q.pending(), [id]);
  q.control(id, 'pause');
  await drain(q, io);
  assert.equal(q.status(id).status, 'paused');
  assert.deepEqual(q.pending(), []);
  io.capacity = available;
  q.control(id, 'resume');
  git.review = async () => { q.control(id, 'cancel'); return 'b'.repeat(40); };
  await drain(q, io);
  assert.equal(q.status(id).status, 'cancelled');
  assert.deepEqual(calls, ['mac:left', 'worker:right', 'mac:test']);
});

test('a crash while Factory owns the queue reconciles ancestry and never launches a second push', async t => {
  for (const onRemote of [true, false]) {
    const { q, id, calls, git, io } = fixture(t);
    const commit = 'b'.repeat(40);
    q.save({ ...q.load(id), status: 'running', phase: 'delivering', card: 'demo#1', head: commit, review: commit });
    q.seal(id);
    git.landed = async () => onRemote;
    await drain(q, io);
    assert.equal(q.status(id).status, onRemote ? 'delivered' : 'blocked');
    assert.deepEqual(calls, onRemote ? ['cleanup', 'board'] : []);
  }
});

test('a negative independent review or failing CI cannot reach review status', async t => {
  for (const stage of ['review', 'deliver']) {
    const { q, id, calls, git, io } = fixture(t);
    git[stage] = async () => { throw Error('failed'); };
    await drain(q, io);
    assert.equal(q.status(id).status, 'blocked');
    assert.deepEqual(calls, ['mac:left', 'worker:right', 'mac:test']);
    assert.deepEqual(q.pending(), []);
  }
});

function repo(t) {
  const dir = temp(t), root = join(dir, 'fixture');
  const git = (...args) => execFileSync('git', ['-C', root, ...args], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
  mkdirSync(root);
  git('init', '-q', '-b', 'dev');
  git('config', 'user.name', 'Captain Test');
  git('config', 'user.email', 'test@example.invalid');
  git('init', '--bare', '-q', '../origin.git');
  git('remote', 'add', 'origin', join(dir, 'origin.git'));
  mkdirSync(join(root, 'lib'));
  writeFileSync(join(root, 'lib/a.mjs'), 'export const a = 1;\n');
  symlinkSync('../outside', join(root, 'lib/link'));
  git('add', '.'); git('commit', '-qm', 'start');
  git('push', '-q', 'origin', 'dev');
  const config = { root, origin: digest(join(dir, 'origin.git')), scope, verify: ['node', '--test'], worker: false };
  const job = { id: 'b'.repeat(24), card: 'demo#1', project: 'demo' };
  return { dir, root, git, job, project: new Project(config, job, dir, join(dir, 'trees')) };
}

test('large mobile project sends a bounded, goal-relevant manifest with an explicit omission count', async t => {
  const { q, id, io } = fixture(t);
  const names = Array.from({ length: 9000 }, (_, i) => 'lib/file-' + String(i).padStart(4, '0') + '.mjs');
  names.push('lib/two/files.mjs');
  const git = io.project();
  git.manifest = async () => names;
  let data;
  io.pi = async (_, host, prompt, payload) => { data = payload; throw Error('fixture'); };
  await drain(q, io);
  assert.equal(q.status(id).status, 'blocked');
  assert.ok(Buffer.byteLength(JSON.stringify(data)) < 230000);
  assert.ok(data.manifest.includes('lib/two/files.mjs'));
  assert.ok(Buffer.byteLength(JSON.stringify(data.manifest)) <= 180000);
  assert.equal(data.manifest.length, 8999);
  assert.equal(data.omitted, 2);
});

test('main-only repository yields an applicable private draft, never a branch, card or delivery', async t => {
  const { root, project, git } = repo(t);
  git('branch', '-m', 'main');
  const base = git('rev-parse', 'main');
  const { q, io, id } = fixture(t);
  const profile = { ...project.profile, draft: true, board: null, worker: false };
  delete profile.verify;
  io.projects.demo = profile;
  io.project = (p, j, dir) => new Project(p, j, dir);
  io.board = new Board();
  io.board.call = () => assert.fail('no board for drafts');
  io.pi = async (_, host, prompt, { task }) => {
    assert.equal(host, 'mac');
    return task ? { edits: [
      { path: 'lib/a.mjs', before: '= 1', after: '= 2' },
      { path: 'lib/new.mjs', before: '', after: 'export const n = 3;\n' }
    ] } : { tasks: [{ name: 'change', files: ['lib/a.mjs', 'lib/new.mjs'], after: [], read: [] }] };
  };
  await drain(q, io);
  const draft = q.status(id);
  assert.equal(draft.status, 'draft', draft.reason);
  assert.equal(draft.head, undefined);
  assert.throws(() => q.control(id, 'cancel'), /closed/);
  const patch = join(q.dir(id), 'proposal.patch');
  git('apply', '--check', patch);
  assert.match(readFileSync(patch, 'utf8'), /export const a = 2/);
  assert.equal(git('rev-parse', 'main'), base);
  assert.equal(git('status', '--porcelain'), '');
  assert.equal(git('branch', '--format=%(refname:short)'), 'main');
  assert.deepEqual(q.pending(), []);
  assert.equal(readFileSync(join(root, 'lib/a.mjs'), 'utf8'), 'export const a = 1;\n');
});

test('late cancellation or profile revocation cannot publish a draft', async t => {
  for (const reason of ['cancel', 'revoke']) {
    const { git, project } = repo(t);
    git('branch', '-m', 'main');
    const { q, io, id } = fixture(t);
    io.projects.demo = { ...project.profile, draft: true, worker: false, board: null };
    io.project = (p, j, dir) => {
      const actual = new Project(p, j, dir);
      const current = actual.current.bind(actual);
      actual.current = async () => {
        await current();
        if (reason === 'cancel') q.control(id, 'cancel');
        else delete io.projects.demo;
      };
      return actual;
    };
    io.pi = async (_, host, prompt, { task }) => task
      ? { edits: [{ path: 'lib/new.mjs', before: '', after: 'draft' }] }
      : { tasks: [{ name: 'change', files: ['lib/new.mjs'], read: [], after: [] }] };
    await drain(q, io);
    assert.equal(q.status(id).status, reason === 'cancel' ? 'cancelled' : 'blocked');
    assert.throws(() => readFileSync(join(q.dir(id), 'proposal.patch')), { code: 'ENOENT' });
  }
});

test('sideDev refuses ambiguous relative destinations; same basename siblings stay distinct', async t => {
  const a = repo(t), b = repo(t);
  const trees = join(a.dir, 'trees');
  for (const f of [a, b]) {
    f.git('switch', '-c', 'main');
    f.project.profile.sideDev = true;
  }
  a.git('remote', 'set-url', 'origin', '../origin.git');
  a.project.profile.origin = digest('../origin.git');
  await assert.rejects(a.project.base(), /absolute origin/);
  assert.equal(a.git('worktree', 'list').split('\n').length, 1);
  const origin = join(a.dir, 'origin.git');
  a.git('remote', 'set-url', 'origin', origin);
  a.project.profile.origin = digest(origin);
  const second = new Project(b.project.profile, b.job, b.dir, trees);
  await a.project.base();
  await second.base();
  assert.notEqual(a.project.side, second.side);
  assert.equal(b.git('-C', second.side, 'rev-parse', '--path-format=absolute', '--git-common-dir'),
    b.git('rev-parse', '--path-format=absolute', '--git-common-dir'));
});

test('opted-in dev sibling keeps main and user files intact; mismatched origin cannot create it', async t => {
  const { git, root, project, job, dir } = repo(t);
  git('switch', '-c', 'main');
  const original = git('rev-parse', 'HEAD');
  writeFileSync(join(root, 'lib/a.mjs'), 'user data');
  await assert.rejects(project.base(), /dev checkout/);
  project.profile.sideDev = true;
  const origin = project.profile.origin;
  project.profile.origin = '0'.repeat(64);
  await assert.rejects(project.base(), /origin mismatch/);
  assert.ok(!git('worktree', 'list').includes('captain-dev'));
  project.profile.origin = origin;
  git('branch', '-d', 'dev');
  assert.equal(await project.base(), original);
  assert.equal(await new Project(project.profile, job, dir, join(dir, 'trees')).base(), original);
  assert.equal(git('branch', '--show-current'), 'main');
  assert.equal(readFileSync(join(root, 'lib/a.mjs'), 'utf8'), 'user data');
  const sibling = project.side;
  assert.equal(git('-C', sibling, 'branch', '--show-current'), 'dev');
  job.base = original;
  job.results = { 0: { output: { 'lib/side.mjs': 'side' } } };
  job.head = await project.candidate();
  await project.checkout();
  git('-C', sibling, 'merge', '--ff-only', job.head);
  const old = process.env.PATH;
  t.after(() => { process.env.PATH = old; });
  process.env.PATH = dir + ':' + old;
  writeFileSync(join(dir, 'megai-task-resources'), '#!/bin/sh\nexit 0\n', { mode: 0o700 });
  await project.cleanup();
  assert.equal(git('branch', '--list', 'task/*'), '');
  assert.equal(git('rev-parse', 'main'), original);
  assert.equal(readFileSync(join(root, 'lib/a.mjs'), 'utf8'), 'user data');
});

test('launchd delivery cannot push a CLI file without real coverage evidence', t => {
  const { dir, git, root } = repo(t);
  const spec = launchSpec(dir, process.execPath);
  const before = git('rev-parse', 'origin/dev');
  const bin = join(dir, '.local/bin');
  mkdirSync(bin, { recursive: true });
  symlinkSync(join(import.meta.dirname, '../scripts/megai_ci.py'), join(bin, 'megai-ci'));
  git('config', 'hook.megai-ci.command', join(import.meta.dirname, '../scripts/megai-ci-pre-push'));
  git('config', 'hook.megai-ci.event', 'pre-push');
  writeFileSync(join(root, 'lib/cli.mjs'), 'console.log("uncovered");\n');
  git('add', '.'); git('commit', '-qm', 'CLI');
  const result = spawnSync('git', ['push', 'origin', 'dev'], { cwd: root,
    env: spec.EnvironmentVariables, encoding: 'utf8' });
  assert.match(result.stderr, /require 100% coverage/);
  assert.equal(git('ls-remote', 'origin', 'dev').split(/\s/)[0], before);
});

test('a cold restart with parallel readers never turns a tracked blob into a new file', async t => {
  const { job, project } = repo(t);
  job.base = await project.base();
  const pair = await Promise.all([project.sources(['lib/a.mjs']), project.sources(['lib/a.mjs'])]);
  assert.equal(pair[1]['lib/a.mjs'], 'export const a = 1;\n');
});

test('crash recovery never overwrites ignored dev data after a remote push', async t => {
  const { job, project, git, root } = repo(t);
  job.base = await project.base();
  job.results = { 0: { output: { 'lib/new.mjs': 'incoming' } } };
  job.head = await project.candidate();
  git('push', 'origin', job.head + ':refs/heads/dev');
  writeFileSync(join(root, '.git/info/exclude'), 'lib/new.mjs\n');
  writeFileSync(join(root, 'lib/new.mjs'), 'keep me');
  await assert.rejects(project.cleanup(), /local dev needs reconciliation/);
  assert.equal(readFileSync(join(root, 'lib/new.mjs'), 'utf8'), 'keep me');
});

test('an unexpired claim survives restart and only dependent writers receive private handoffs', async t => {
  const { q, id, io, calls } = fixture(t);
  const initial = { ...q.load(id), status: 'running', phase: 'work', plan,
    claims: { 0: { host: 'worker', until: Date.now() + 300000 } } };
  q.save(initial);
  const propose = io.pi;
  io.pi = async (...args) => {
    const { task, handoffs } = args[3];
    const idx = plan.findIndex(p => p.name === task.name);
    const lease = q.status(id).tasks[idx];
    assert.ok(Date.parse(lease.reservedUntil) > Date.now());
    assert.equal(lease.host, args[1]);
    assert.deepEqual(handoffs, idx === 2 ? { 0: 'left hint', 1: 'right hint' } : {});
    return { ...await propose(...args), note: task.name + ' hint' };
  };
  await drain(q, io);
  assert.equal(q.status(id).status, 'waiting');
  assert.match(q.status(id).reason, /claim/);
  assert.deepEqual(calls, ['mac:right']);
  const job = q.load(id);
  job.claims[0].until = Date.now() - 1;
  q.save(job);
  await drain(q, io);
  assert.deepEqual(calls, ['mac:right', 'mac:left', 'mac:test', 'push', 'cleanup', 'board']);
  assert.equal(q.status(id).status, 'delivered');
  assert.deepEqual(q.load(id).claims, {});
});

test('Mac memory sizing learns only from local measurements under the same policy', t => {
  const { dir, q } = fixture(t);
  const key = digest('demo');
  assert.equal(q.budget(key), 3072);
  for (const peak of [200, 300, 320]) q.observe(key, peak);
  const next = new Queue(dir);
  assert.equal(next.budget(key), 2048);
  assert.equal(next.budget(digest('other')), 3072);
  next.observe(key, 1900);
  assert.equal(next.budget(key), 3072);
});

test('a lost last-writer checkpoint jumps to integration without replay', async t => {
  const { q, id, io, calls } = fixture(t);
  q.save({ ...q.load(id), plan, results: { 0: {}, 1: {}, 2: {} }, phase: 'work', status: 'running' });
  await drain(q, io);
  assert.deepEqual(calls, ['push', 'cleanup', 'board']);
});

test('concurrent resume cannot remove a cancellation acknowledged by a second client', t => {
  const dir = temp(t), q = new Queue(dir), mobile = new Queue(dir);
  const id = q.start('demo', 'Do not deliver');
  q.control(id, 'pause');
  q.save({ ...q.load(id), status: 'paused' });
  // Interrupt after the desktop reads the current decision, before it writes.
  const cursor = q.cursor.bind(q);
  let pending = true;
  q.cursor = key => {
    const state = cursor(key);
    if (pending) { pending = false; mobile.control(key, 'cancel'); }
    return state;
  };
  try { q.control(id, 'resume'); } catch { /* losing resume is allowed */ }
  assert.equal(pending, false);
  assert.equal(mobile.hold(id), 'cancel');
  assert.throws(() => q.seal(id));
});

test('removing a profile during preflight prevents sending a worker proposal', async t => {
  const { q, id, io, calls } = fixture(t);
  const file = join(q.root, 'profiles.json');
  writeFileSync(file, JSON.stringify(io.projects));
  io.profiles = () => JSON.parse(readFileSync(file));
  io.board.fence = async () => writeFileSync(file, '{}');
  await drain(q, io);
  assert.deepEqual(calls, []);
  assert.equal(q.status(id).status, 'blocked');
});

test('fleet mac excludes a reachable host; auto routing refusal runs only the outstanding step locally', async t => {
  const { q, id, io, calls, dir } = fixture(t);
  const path = process.env.PATH;
  t.after(() => { process.env.PATH = path; });
  process.env.PATH = dir + ':' + path;
  const stub = (name, code) => writeFileSync(join(dir, name), '#!/bin/sh\n' + code + '\n', { mode: 0o700 });
  stub('megai-task-resources', 'echo 1');
  stub('fleet', 'echo mac');
  stub('worker', 'if [ "$1" = probe ]; then echo "worker: host answers (0 heavy jobs, load 0.01 on 20 CPUs)"; else echo "worker: fleet mode is \'auto\' and host does not answer, so this job runs on this Mac." >&2; exit 3; fi');
  assert.equal((await capacity(true)).worker, 0);
  stub('fleet', 'if [ "$1" = mode ]; then echo auto; else echo mac+worker; fi');
  assert.equal((await capacity(true)).worker, 1);
  io.capacity = capacity;
  const local = io.pi;
  io.pi = (...args) => args[1] === 'worker' ? invokePi(...args) : local(...args);
  await drain(q, io);
  assert.deepEqual(calls, ['mac:left', 'mac:right', 'mac:test', 'push', 'cleanup', 'board']);
});

test('commit blocked review before remote notification; an unavailable board cannot eat a resume', async t => {
  const { q, id, git, io } = fixture(t);
  let snapshot;
  git.review = async () => { throw Error('rejected'); };
  io.board.note = async () => {
    snapshot = q.status(id);
    q.control(id, 'resume');
    throw Error('offline');
  };
  await drain(q, io);
  assert.equal(snapshot.status, 'blocked');
  assert.equal(snapshot.reason, 'rejected');
  assert.ok(q.resuming(q.load(id)));
});

test('a cancelled goal is terminal even without profile or board access', async t => {
  const { q, id, io, calls } = fixture(t);
  q.save({ ...q.load(id), status: 'blocked', card: 'demo#1' });
  io.profiles = () => ({});
  io.board.note = async () => { throw Error('offline'); };
  q.control(id, 'cancel');
  await drain(q, io);
  assert.equal(q.status(id).status, 'cancelled');
  assert.match(q.status(id).boardNotice, /unable/);
  assert.deepEqual(calls, []);
});

test('a text edit keeps a leading UTF-8 BOM and unchanged bytes', async t => {
  const { git, job, project, root } = repo(t);
  const path = 'lib/a.mjs', original = '\ufeffexport const a = 1;\r\n';
  writeFileSync(join(root, path), original);
  git('commit', '-qam', 'BOM');
  git('push', 'origin', 'dev');
  job.base = await project.base();
  const output = edit(plan[0], await project.sources([path]), [{ path, before: '1', after: '2' }]);
  assert.equal(output[path], original.replace('1', '2'));
});

test('cleanup refuses both hidden tracked changes and ignored files in the retained task worktree', async t => {
  const { git, job, project, root, dir } = repo(t);
  job.base = await project.base();
  job.results = { 0: { output: { 'lib/new.mjs': 'incoming' } } };
  job.head = await project.candidate();
  await project.checkout();
  git('merge', '--ff-only', job.head);
  const old = process.env.PATH;
  t.after(() => { process.env.PATH = old; });
  process.env.PATH = dir + ':' + old;
  writeFileSync(join(dir, 'megai-task-resources'), '#!/bin/sh\nexit 0\n', { mode: 0o700 });
  writeFileSync(join(root, '.git/info/exclude'), 'sentinel\n');
  const sentinel = join(project.tree, 'sentinel');
  writeFileSync(sentinel, 'local');
  await assert.rejects(project.cleanup(), /checkout changed/);
  assert.equal(readFileSync(sentinel, 'utf8'), 'local');
  rmSync(sentinel);
  git('-C', project.tree, 'update-index', '--assume-unchanged', 'lib/new.mjs');
  writeFileSync(join(project.tree, 'lib/new.mjs'), 'private');
  await assert.rejects(project.cleanup(), /checkout changed/);
  assert.equal(readFileSync(join(project.tree, 'lib/new.mjs'), 'utf8'), 'private');
});

test('a stuck proposal dies as a group, not just its launcher, and the next request runs', { timeout: 6500 }, async t => {
  const dir = temp(t);
  const child = join(dir, 'child');
  const script = 'trap "" TERM; sleep 3 & echo $! > child; wait';
  const started = Date.now();
  await assert.rejects(run('/bin/sh', ['-c', script], { cwd: dir, timeout: 300, group: true }), /timeout/);
  assert.ok(Date.now() - started < 2500);
  const pid = Number(readFileSync(child, 'utf8'));
  assert.throws(() => process.kill(pid, 0), { code: 'ESRCH' });
  assert.equal((await run('/bin/echo', ['ok'], { group: true })).stdout.trim(), 'ok');
});

test('Factory owns the slot directly and a policy revoked during admission stops the real verifier', async t => {
  const { dir, job, project } = repo(t);
  job.base = await project.base();
  job.results = { 0: { output: { 'lib/b.mjs': 'text' } } };
  job.head = job.review = await project.candidate();
  const profileFile = join(dir, 'projects.json');
  writeFileSync(profileFile, JSON.stringify({ demo: project.profile }), { mode: 0o600 });
  job.policy = digest(JSON.stringify(project.profile));
  const old = process.env.PATH;
  t.after(() => { process.env.PATH = old; });
  process.env.PATH = dir + ':' + old;
  const stub = (name, script) => writeFileSync(join(dir, name), '#!/bin/sh\nset -e\n' + script, { mode: 0o700 });
  await project.checkout();
  stub('megai-deliver', 'while test "$1" != --verify; do shift; done; shift; echo "$1" > ../launcher; cd "' + project.tree + '"; exec "$@"');
  stub('megai-task-resources', 'shift 4; echo "{}" > "' + profileFile + '"; exec "$@"');
  stub('megai-ci', 'touch "' + join(dir, 'started') + '"');
  await assert.rejects(project.deliver({}, () => {}, profileFile), /Factory refused/);
  assert.equal(readFileSync(join(dir, 'launcher'), 'utf8').trim(), 'megai-task-resources');
  assert.throws(() => readFileSync(join(dir, 'started')), { code: 'ENOENT' });
  assert.match(readFileSync(join(dir, 'factory.log'), 'utf8'), /profile revoked/);
});

test('the single integrator builds a pinned candidate, without changing dev or following links', async t => {
  const { git, job, project } = repo(t);
  job.base = await project.base();
  assert.deepEqual(await project.sources(['lib/a.mjs', 'lib/new.mjs']), {
    'lib/a.mjs': 'export const a = 1;\n', 'lib/new.mjs': null
  });
  await assert.rejects(project.sources(['lib/link/b.mjs']), /unsafe/);
  await assert.rejects(project.sources(['lib/A.mjs']), /unsafe/);
  job.results = { 0: { output: { 'lib/a.mjs': 'export const a = 2;\n' } } };
  job.head = await project.candidate();
  await project.checkout();
  await project.checkout();
  assert.equal(git('rev-parse', job.head + '^'), job.base);
  assert.equal(git('show', job.head + ':lib/a.mjs'), 'export const a = 2;');
  assert.equal(git('rev-parse', 'dev'), job.base);
  await assert.rejects(project.deliver(), /review/);
  git('commit', '--allow-empty', '-qm', 'moved'); git('push', 'origin', 'dev');
  await assert.rejects(project.current(), /moved/);
});

test('only independent, owned text proposals can run together; dependency order survives recovery', () => {
  validatePlan(plan, scope);
  assert.deepEqual(schedule(plan, {}, 1, 1), { 0: 'mac', 1: 'worker' });
  assert.deepEqual(schedule(plan, { 0: {} }, 0, 1), { 1: 'worker' });
  assert.deepEqual(schedule(plan, { 0: {}, 1: {} }, 1, 1), { 2: 'mac' });
  assert.deepEqual(schedule(plan, {}, 0, 0), {});
  for (const change of [{ after: [1] }, { files: ['lib/A.mjs'] }, { files: ['lib/../x.mjs'] },
    { files: ['.git/config'] }, { read: ['lib/a.mjs'] }, { files: ['lib/.env'] }, { files: ['scripts/x.mjs'] }]) {
    assert.throws(() => validatePlan([plan[0], { ...plan[1], ...change }], scope));
  }
  const files = { 'lib/a.mjs': 'old value' };
  const patch = { path: 'lib/a.mjs', before: 'old', after: 'new' };
  assert.deepEqual(edit(plan[0], files, [patch]), { 'lib/a.mjs': 'new value' });
  for (const change of [{ path: 'lib/b.mjs' }, { before: 'not here' }, { before: '' }, { after: 'old' }]) {
    assert.throws(() => edit(plan[0], files, [{ ...patch, ...change }]));
  }
});

function temp(t) {
  const dir = mkdtempSync(join(tmpdir(), 'captain-unit-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return dir;
}

test('a second client finds the same goal after restart and cannot race a pause against delivery', t => {
  const dir = temp(t), q = new Queue(dir);
  const id = q.start('demo', 'Two files', 'mobile-1');
  const desktop = new Queue(dir);
  assert.equal(desktop.start('demo', 'Two files', 'mobile-1'), id);
  assert.throws(() => desktop.start('demo', 'Other goal', 'mobile-1'), /key/);
  assert.deepEqual(q.pending(), [id]);
  assert.throws(() => q.control('../', 'cancel'));
  desktop.control(id, 'pause');
  assert.throws(() => q.seal(id), /pause/);
  q.save({ ...q.load(id), status: 'paused' });
  q.sleep(id);
  desktop.control(id, 'resume');
  assert.deepEqual(q.pending(), [id]);
  q.seal(id);
  assert.throws(() => desktop.control(id, 'cancel'), /deliver/);
});
