import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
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
  assert.deepEqual(Object.keys(spec.EnvironmentVariables).sort(), ['HOME', 'PATH']);
  assert.ok(!spec.KeepAlive && !spec.Sockets);
});
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Queue } from '../scripts/captain/queue.mjs';
import { Board } from '../scripts/captain/board.mjs';
import { execFileSync } from 'node:child_process';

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
});
import { validatePlan, edit, schedule } from '../scripts/captain/engine.mjs';

const plan = [
  { name: 'left', after: [], files: ['lib/a.mjs'], read: [] },
  { name: 'right', after: [], files: ['lib/b.mjs'], read: [] },
  { name: 'test', after: [0, 1], files: ['tests/result.test.mjs'], read: ['lib/a.mjs'] }
];
const scope = ['lib/', 'tests/'];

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
  const a = cli('start', 'demo', 'a goal');
  assert.equal(cli('status', a.id).goal, 'a goal');
  assert.equal(cli('pause', a.id).control, 'pause');
  assert.equal(cli('list').length, 1);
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
    projects: { demo: { scope, worker: true } }, project: () => git,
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
  const config = { root, scope, verify: ['node', '--test'], worker: false };
  const job = { id: 'b'.repeat(24), card: 'demo#1', project: 'demo' };
  return { dir, root, git, job, project: new Project(config, job, dir, join(dir, 'trees')) };
}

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
