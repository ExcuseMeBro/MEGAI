// A task the user sent back must be delivered with a regression test or a recorded exemption.
// Same native-Pi approach as pi-factory.test.mjs: real Git, faux model, HTTP fixture for Brokan.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { tmpdir } from 'node:os';
import { execFileSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { piPackageRoot } from './pi-package.mjs';
import * as guard from '../pi-defaults/extensions/megai-test-guard/guard.mjs';
import * as regression from '../pi-defaults/opt-in/factory/regression.mjs';

const root = piPackageRoot();
const { createAgentSession, DefaultResourceLoader, ModelRuntime, SessionManager, SettingsManager } =
  await import(pathToFileURL(join(root, 'dist/index.js')));
const { fauxProvider, fauxAssistantMessage, fauxToolCall, InMemoryCredentialStore } =
  await import(pathToFileURL(join(dirname(root), 'pi-ai/dist/index.js')));
const factoryPath = fileURLToPath(new URL('../pi-defaults/opt-in/factory/index.ts', import.meta.url));
const guardPath = fileURLToPath(new URL('../pi-defaults/extensions/megai-test-guard/index.ts', import.meta.url));
const project = 'factory-fixture';
const options = { timeout: 60_000, skip: process.platform === 'win32' };

const REVIEWER = `import { appendFileSync, readFileSync, writeFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
const agentDir = dirname(dirname(dirname(fileURLToPath(import.meta.url))));
const args = process.argv.slice(2), opt = {};
for (let i = 0; i < args.length; i += 2) opt[args[i]] = args[i + 1];
const head = execFileSync('git', ['rev-parse', 'HEAD'], { encoding: 'utf8' }).trim();
appendFileSync(join(agentDir, 'review-calls.jsonl'), JSON.stringify({ head, goal: readFileSync(opt['--goal-file'], 'utf8') }) + '\\n');
const report = join(agentDir, 'report-' + process.pid + '.md');
writeFileSync(report, '### none\\nVerdict: ship');
console.log('report: ' + report);
console.log('Risk: Low; findings: 0 (critical 0, high 0, medium 0, low 0); verdict: ship');
`;
// The preparation worker: writes the product file; `test`/`exempt` add coverage.
const WORKER = `import { execFileSync } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { basename } from 'node:path';
import { createInterface } from 'node:readline';
const id = basename(process.cwd()), send = event => process.stdout.write(JSON.stringify(event) + '\\n');
for await (const line of createInterface({ input: process.stdin })) {
  const command = JSON.parse(line);
  if (command.type === 'get_state') { send({ type: 'response', id: command.id, success: true, data: { model: { provider: process.argv[7] ?? '', id: 'fixture' }, thinkingLevel: 'low' } }); continue; }
  send({ type: 'response', id: command.id, success: true, data: { disposition: 'started' } });
  const mode = await (await fetch(process.env.PI_FACTORY_TEST_URL + '/worker', { method: 'POST', body: JSON.stringify({ id: Number(id), message: command.message }) })).text();
  writeFileSync('work-' + id + '.txt', String(process.pid));
  if (mode === 'test') { mkdirSync('tests', { recursive: true }); writeFileSync('tests/work-' + id + '.test.mjs', 'assert.equal(fixed(), true);\\n'); }
  execFileSync('git', ['add', '-A']);
  execFileSync('git', ['commit', '-qm', 'Prepare ' + id + (mode === 'exempt' ? '\\n\\nRegression-Test: none - only button wording changed' : '')]);
  send({ type: 'message_end', message: { role: 'assistant', stopReason: 'stop', content: [{ type: 'text', text: 'FACTORY_READY' }] } });
  send({ type: 'agent_settled', aborted: false });
}
`;

function gitRepo(t) {
  const base = realpathSync(mkdtempSync(join(tmpdir(), 'pi-regression-')));
  t.after(() => rmSync(base, { recursive: true, force: true }));
  const work = join(base, 'checkout');
  const git = (dir, ...args) => execFileSync('git', ['-C', dir, ...args], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
  execFileSync('git', ['init', '-q', '--bare', join(base, 'remote.git')]);
  execFileSync('git', ['init', '-q', work]);
  git(work, 'config', 'user.email', 'factory@example.invalid');
  git(work, 'config', 'user.name', 'Factory Fixture');
  git(work, 'switch', '-qc', 'dev');
  mkdirSync(join(work, 'tests'));
  writeFileSync(join(work, 'calc.mjs'), 'export const add = (a, b) => a + b;\n');
  writeFileSync(join(work, 'tests/calc.test.mjs'), 'assert.equal(add(1, 1), 2);\nassert.equal(add(2, 2), 4);\n');
  git(work, 'add', '-A'); git(work, 'commit', '-qm', 'Base');
  git(work, 'remote', 'add', 'origin', 'https://github.com/test/factory-fixture.git');
  const write = (dir, files, message) => {
    for (const [path, text] of Object.entries(files)) { mkdirSync(dirname(join(dir, path)), { recursive: true }); writeFileSync(join(dir, path), text); }
    git(dir, 'add', '-A'); git(dir, 'commit', '-qm', message);
    return git(dir, 'rev-parse', 'HEAD');
  };
  return { base, work, git, write };
}

test('coverage: assertions added or changed in test files count; everything else does not', t => {
  const { work, git, write } = gitRepo(t);
  const base = git(work, 'rev-parse', 'HEAD');
  const cases = [
    ['source only', { 'calc.mjs': 'export const add = (a, b) => Number(a) + Number(b);\n' }, 'x', []],
    ['new assertion', { 'tests/calc.test.mjs': 'assert.equal(add(1, 1), 2);\nassert.equal(add(2, 2), 4);\nassert.equal(add("1", 1), 2);\n' }, 'x', ['tests/calc.test.mjs']],
    ['changed assertion', { 'tests/calc.test.mjs': 'assert.equal(add(1, 1), 3);\nassert.equal(add(2, 2), 4);\n' }, 'x', ['tests/calc.test.mjs']],
    ['moved assertion', { 'tests/calc.test.mjs': 'assert.equal(add(2, 2), 4);\nassert.equal(add(1, 1), 2);\n' }, 'x', []],
    ['deleted assertion', { 'tests/calc.test.mjs': 'assert.equal(add(1, 1), 2);\n' }, 'x', []],
    ['comment, import, empty test', { 'tests/more.test.mjs': "import assert from 'node:assert/strict';\n// assert.equal(1, 1)\ntest('x', () => {});\n" }, 'x', []],
    ['assertion outside tests', { 'src/check.mjs': 'assert.equal(1, 1);\n' }, 'x', []],
    ['assertion text in a doc', { 'tests/README.md': 'assert.equal(1, 1);\n' }, 'x', []],
    ['pytest', { 'tests/test_calc.py': 'def test_add():\n    assert add("1", 1) == 2\n' }, 'x', ['tests/test_calc.py']],
    ['Go', { 'calc_test.go': 'func TestAdd(t *testing.T) {\n\tt.Errorf("want 2")\n}\n' }, 'x', ['calc_test.go']],
    ['file name with a space', { 'tests/my calc.test.mjs': 'assert.ok(add("1", 1) === 2);\n' }, 'x', ['tests/my calc.test.mjs']],
  ];
  for (const [name, files, message, expected] of cases) {
    git(work, 'reset', '-q', '--hard', base); git(work, 'clean', '-qfd');
    const head = write(work, files, message);
    assert.deepEqual(regression.coverage(work, base, head).files, expected, name);
    assert.equal(regression.covered(regression.coverage(work, base, head)), expected.length > 0, name);
  }
  // User Git settings and non-ASCII names do not hide a test.
  git(work, 'reset', '-q', '--hard', base); git(work, 'clean', '-qfd');
  git(work, 'config', 'diff.noprefix', 'true');
  const named = write(work, { 'tests/o‘zbek.test.mjs': 'assert.ok(add("1", 1) === 2);\n' }, 'named');
  assert.deepEqual(regression.coverage(work, base, named).files, ['tests/o‘zbek.test.mjs']);
  // An unchanged assertion text in another file is a moved line, a second copy is a new one.
  git(work, 'reset', '-q', '--hard', base); git(work, 'clean', '-qfd');
  const split = write(work, { 'tests/calc.test.mjs': 'assert.equal(add(1, 1), 2);\n', 'tests/other.test.mjs': 'assert.equal(add(2, 2), 4);\n' }, 'split');
  assert.deepEqual(regression.coverage(work, base, split).files, []);
});

test('exemption: needs a reason, is read from any commit of the change, and unreadable ranges throw', t => {
  const { work, git, write } = gitRepo(t);
  const base = git(work, 'rev-parse', 'HEAD');
  for (const [message, reason] of [
    ['Copy\n\nRegression-Test: none - only the button label changed', 'only the button label changed'],
    ['Copy\n\nregression-test: none: only the button label changed', 'only the button label changed'],
    ['Copy\n\nRegression-Test: none — faqat tugma matni o\'zgardi', 'faqat tugma matni o\'zgardi'],
    ['Copy\n\nRegression-Test: none', undefined],
    ['Copy\n\nRegression-Test: none - no', undefined],
    ['Copy\n\nRegression-Test:', undefined],
    ['Copy\n\nThe text Regression-Test: none - is not a trailer here', undefined],
    ['Copy\n\nRegression-Test: none -\nthe reason is on another line', undefined],
  ]) {
    git(work, 'reset', '-q', '--hard', base);
    write(work, { 'label.txt': `${message}\n` }, message);
    const head = write(work, { 'later.txt': 'later\n' }, 'Later commit');
    assert.equal(regression.coverage(work, base, head).exempt, reason, message);
    assert.equal(regression.covered(regression.coverage(work, base, head)), Boolean(reason), message);
  }
  assert.throws(() => regression.coverage(work, base, 'no-such-ref'));
});

test('definitions: the guard and Factory agree on what a test file and an assertion are', () => {
  for (const name of ['TEST_PATH', 'DOC_PATH', 'ASSERTION']) assert.equal(String(regression[name]), String(guard[name]), name);
  assert.equal(regression.REGRESSION_GATE, guard.REGRESSION_GATE);
});

test('owed: feedback is remembered across agent notes until settled; a damaged list is an error', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'pi-owed-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const me = id => ({ id, author: 'me', body: 'Broken on mobile.', created_at: '' });
  const pi = id => ({ id, author: 'pi', body: 'Note.', created_at: '' });
  assert.equal(await regression.recordOwed(dir, project, 1, [me(1)]), false, 'scope note before any agent work');
  assert.equal(await regression.recordOwed(dir, project, 1, [pi(1), me(2)]), true);
  assert.equal(await regression.recordOwed(dir, project, 1, [pi(1), me(2), pi(3)]), true, 'an agent note does not clear it');
  assert.equal(await regression.recordOwed(dir, project, 2, [pi(1)]), false, 'other tasks are unaffected');
  await regression.settleOwed(dir, project, 1);
  assert.equal(await regression.recordOwed(dir, project, 1, [pi(1), me(2), pi(3)]), false);
  assert.equal(await regression.recordOwed(dir, project, 1, [pi(1), me(2), pi(3), me(4)]), true, 'new feedback owes a new test');
  writeFileSync(regression.owedPath(dir, project), '[]');
  await assert.rejects(regression.recordOwed(dir, project, 1, [pi(1)]));
  assert.throws(() => regression.owedPath(dir, '../x'));
});

test('guard: only dev pushes of the active returned task are checked, and it fails closed', t => {
  const { base, work, git, write } = gitRepo(t);
  const remote = join(base, 'remote.git');
  git(work, 'push', '-q', remote, 'dev');
  t.after(() => { delete globalThis[guard.REGRESSION_GATE]; });
  const push = { dir: work, remote, src: 'HEAD', dst: 'dev' };
  git(work, 'switch', '-qc', 'task/x');
  write(work, { 'calc.mjs': 'export const add = (a, b) => Number(a) + Number(b);\n' }, 'Fix');
  assert.equal(guard.regressionGate(), undefined);
  assert.deepEqual(guard.checkRegression(push, undefined), [], 'no requirement outside a returned task');
  globalThis[guard.REGRESSION_GATE] = { label: 'Factory x#1', check: (dir, from, to) => regression.covered(regression.coverage(dir, from, to)) ? [] : [regression.MISSING] };
  const gate = guard.regressionGate();
  const findings = guard.checkRegression(push, gate);
  assert.match(findings[0], /^Factory x#1: the task came back/);
  assert.match(guard.regressionReason(findings), /Regression-Test: none - <why>/);
  assert.deepEqual(guard.findDevPushes('git push origin task/x', work), [], 'other branches are not checked');
  assert.equal(guard.checkRegression({ ...push, dir: null }, gate).length, 1);
  assert.equal(guard.checkRegression({ ...push, dir: join(base, 'later') }, gate).length, 1);
  assert.equal(guard.checkRegression({ ...push, src: 'no-such-ref' }, gate).length, 1);
  assert.equal(guard.checkRegression({ ...push, remote: join(base, 'missing.git') }, gate).length, 1);
  // Someone else's test on dev does not cover this change.
  const other = join(base, 'other');
  execFileSync('git', ['clone', '-q', '-b', 'dev', remote, other]);
  git(other, 'config', 'user.email', 'o@example.invalid'); git(other, 'config', 'user.name', 'O');
  write(other, { 'tests/other.test.mjs': 'assert.ok(other());\n' }, 'Other work');
  git(other, 'push', '-q', 'origin', 'dev');
  git(work, 'fetch', '-q', remote, 'dev');
  git(work, 'merge', '-q', '--no-edit', 'FETCH_HEAD');
  assert.equal(guard.checkRegression(push, gate).length, 1);
  write(work, { 'tests/calc.test.mjs': 'assert.equal(add(1, 1), 2);\nassert.equal(add(2, 2), 4);\nassert.equal(add("1", 1), 2);\n' }, 'Test');
  assert.deepEqual(guard.checkRegression(push, gate), []);
});

// ---- Factory runs in native Pi -------------------------------------------------

async function fixture(t, { tasks = [{ id: 1, status: 'todo' }], review, parallel = false } = {}) {
  const { base, work: cwd, git, write } = gitRepo(t);
  const agentDir = join(base, 'agent'), remote = join(base, 'remote.git');
  mkdirSync(agentDir);
  const saved = ['PI_CODING_AGENT_DIR', 'PATH', 'PI_FACTORY_TEST_URL', 'MEGAI_FACTORY_CLUSTER_URL', 'MEGAI_FACTORY_CLUSTER_WORKER', 'MEGAI_FACTORY_CLUSTER_TOKEN']
    .map(key => [key, process.env[key]]);
  for (const [key] of saved.slice(3)) delete process.env[key];
  process.env.PI_CODING_AGENT_DIR = agentDir;
  writeFileSync(join(agentDir, 'factory.json'), JSON.stringify({ review: review ? { enabled: true, ...review } : { enabled: false } }));
  mkdirSync(join(agentDir, 'skills/megai-change-review'), { recursive: true });
  writeFileSync(join(agentDir, 'skills/megai-change-review/review.mjs'), REVIEWER);
  git(cwd, 'push', '-q', remote, 'dev');
  // `origin` keeps its GitHub URL for the board check; the wrapper sends its traffic to the local remote.
  const bin = join(base, 'bin'), actual = execFileSync('which', ['git'], { encoding: 'utf8' }).trim();
  mkdirSync(bin);
  writeFileSync(join(bin, 'git'), `#!/bin/sh
case " $* " in
  *" fetch "*|*" push "*|*" ls-remote "*) exec ${JSON.stringify(actual)} -c url.${JSON.stringify(remote)}.insteadOf=https://github.com/test/factory-fixture.git "$@" ;;
esac
exec ${JSON.stringify(actual)} "$@"
`);
  writeFileSync(join(base, 'worker.mjs'), WORKER);
  writeFileSync(join(bin, 'pi'), `#!/bin/sh
exec ${JSON.stringify(process.execPath)} ${JSON.stringify(join(base, 'worker.mjs'))} "$@"
`);
  for (const file of ['git', 'pi']) chmodSync(join(bin, file), 0o700);
  process.env.PATH = `${bin}:${process.env.PATH}`;
  const state = { tasks: tasks.map(task => ({ human: false, project, ...task })), comments: {}, worker: () => 'plain', prompts: [] };
  const originalFetch = globalThis.fetch;
  const server = createServer(async (req, res) => {
    if (req.url === '/worker') {
      let body = '';
      for await (const chunk of req) body += chunk;
      const call = JSON.parse(body);
      state.prompts.push(call.message);
      res.end(state.worker(call.id, state.prompts.length));
      return;
    }
    const id = /^\/api\/tasks\/(\d+)$/.exec(req.url)?.[1];
    const body = id ? { task: state.tasks.find(task => task.id === Number(id)), comments: state.comments[id] ?? [] }
      : { projects: [{ slug: project, archived: false, repos: ['test/factory-fixture'] }], tasks: state.tasks };
    res.setHeader('content-type', 'application/json');
    res.end(JSON.stringify(body));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const local = `http://127.0.0.1:${server.address().port}`;
  process.env.PI_FACTORY_TEST_URL = local;
  globalThis.fetch = (url, init) => originalFetch(String(url).replace('http://127.0.0.1:1317', local), init);
  const sessions = [];
  t.after(async () => {
    for (const session of sessions) session.dispose();
    globalThis.fetch = originalFetch;
    for (const [key, value] of saved) { if (value === undefined) delete process.env[key]; else process.env[key] = value; }
    server.close(); server.closeAllConnections();
  });
  async function run(respond, command = '/factory', starts = true) {
    const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false } }, { projectTrusted: true });
    const resourceLoader = new DefaultResourceLoader({ cwd, agentDir, settingsManager,
      additionalExtensionPaths: [factoryPath, guardPath], noSkills: true, noContextFiles: true, noPromptTemplates: true, noThemes: true });
    await resourceLoader.reload();
    assert.deepEqual(resourceLoader.getExtensions().errors, []);
    const modelRuntime = await ModelRuntime.create({ credentials: new InMemoryCredentialStore(),
      modelsPath: null, modelsStorePath: join(base, 'models-cache.json'), refreshOnCreate: false });
    const faux = fauxProvider({ models: [{ id: 'fixture', reasoning: true }] });
    modelRuntime.registerNativeProvider(faux.provider);
    const notices = [], errors = [], prompts = [];
    const { session } = await createAgentSession({ cwd, agentDir, resourceLoader, settingsManager, modelRuntime,
      model: faux.getModel(), thinkingLevel: 'low', sessionManager: SessionManager.inMemory(cwd), tools: ['bash'] });
    sessions.push(session);
    await session.bindExtensions({ mode: 'rpc', uiContext: { notify: message => notices.push(message), setStatus: () => {} },
      abortHandler: () => { void session.abort(); }, onError: error => errors.push(error) });
    // respond(prompt, n, toolText) returns text, or { bash } to run one real bash tool call.
    faux.setResponses(Array.from({ length: 24 }, () => async context => {
      const last = context.messages.at(-1);
      const text = message => typeof message.content === 'string' ? message.content : message.content.map(block => block.text ?? '').join('\n');
      const tool = last.role === 'toolResult' ? text(last) : undefined;
      if (tool === undefined) prompts.push(text(context.messages.filter(message => message.role === 'user').at(-1)));
      const reply = await respond(prompts.at(-1), prompts.length, tool);
      return typeof reply === 'string' ? fauxAssistantMessage(reply)
        : fauxAssistantMessage([fauxToolCall('bash', { command: reply.bash })], { stopReason: 'toolUse' });
    }));
    const done = new Promise(resolve => { const stop = session.subscribe(event => { if (event.type === 'agent_settled') { stop(); resolve(); } }); });
    if (command.includes('parallel')) {
      await session.prompt(command);
      const deadline = Date.now() + 40_000;
      while (Date.now() < deadline && !notices.some(x => /handed off\. Queue|No eligible|retained|blocked/.test(x))) await new Promise(resolve => setTimeout(resolve, 25));
      await new Promise(resolve => setTimeout(resolve, 200));
    } else {
      await session.prompt(command);
      if (starts) await done;
    }
    assert.deepEqual(errors, []);
    return { notices, prompts };
  }
  const worktree = id => {
    const wt = join(base, `seq-${id}`);
    if (!existsSync(wt)) git(cwd, 'worktree', 'add', '-q', '-b', `task/seq-${id}`, wt, 'dev');
    return wt;
  };
  return { base, cwd, agentDir, remote, git, write, state, run, worktree,
    sendBack: id => { state.comments[id] = [{ id: 10, author: 'pi', body: 'Delivered.', created_at: '' }, { id: 11, author: 'me', body: 'Adding text fails.', created_at: '' }]; },
    owed: () => regression.readOwed(agentDir, project),
    remoteDev: () => git(remote, 'rev-parse', 'dev'),
    reviews: () => existsSync(join(agentDir, 'review-calls.jsonl')) ? readFileSync(join(agentDir, 'review-calls.jsonl'), 'utf8').trim().split('\n').map(line => JSON.parse(line)) : [] };
}
const FIX = { 'calc.mjs': 'export const add = (a, b) => Number(a) + Number(b);\n' };
const TEST = { 'tests/calc.test.mjs': 'assert.equal(add(1, 1), 2);\nassert.equal(add(2, 2), 4);\nassert.equal(add("1", 1), 2);\n' };

test('ungated: a push without a test is blocked, with one it is delivered and the requirement ends', options, async t => {
  const f = await fixture(t);
  f.sendBack(1);
  const wt = f.worktree(1), before = f.remoteDev();
  f.write(wt, FIX, 'Fix');
  let step = 0;
  const push = { bash: `cd ${wt} && git push origin task/seq-1:dev` };
  const { prompts, notices } = await f.run((prompt, n, tool) => {
    step++;
    if (step === 1) { assert.match(prompt, /came back after earlier work[\s\S]*Regression test required/); return push; }
    if (step === 2) {
      assert.match(tool, /needs a regression test/);
      assert.equal(f.remoteDev(), before);
      // A commit chained before the push cannot hide the missing test either.
      return { bash: `cd ${wt} && git commit -q --allow-empty -m x && git push origin task/seq-1:dev` };
    }
    if (step === 3) { assert.match(tool, /runs in the same call as the dev push/); assert.equal(f.remoteDev(), before); f.write(wt, TEST, 'Test'); return push; }
    assert.doesNotMatch(tool, /blocked/);
    f.state.tasks[0].status = 'review';
    return 'Delivered.';
  });
  assert.equal(prompts.length, 1);
  assert.equal(f.remoteDev(), f.git(wt, 'rev-parse', 'HEAD'));
  assert.deepEqual(await f.owed(), {});
  assert.ok(notices.some(x => x.includes('1 handed off')), notices.join('\n'));
  assert.equal(globalThis[guard.REGRESSION_GATE], undefined);
});

test('ungated: a task without feedback is pushed as before', options, async t => {
  const f = await fixture(t);
  const wt = f.worktree(1);
  f.write(wt, FIX, 'Fix');
  let step = 0;
  const { prompts } = await f.run((prompt, n, tool) => {
    if (++step === 1) { assert.doesNotMatch(prompt, /came back/); return { bash: `cd ${wt} && git push origin task/seq-1:dev` }; }
    assert.doesNotMatch(tool, /blocked/);
    f.state.tasks[0].status = 'review';
    return 'Delivered.';
  });
  assert.equal(prompts.length, 1);
  assert.equal(f.remoteDev(), f.git(wt, 'rev-parse', 'HEAD'));
});

test('ungated: an exemption trailer allows the push and is shown to the user once', options, async t => {
  const f = await fixture(t);
  f.sendBack(1);
  const wt = f.worktree(1);
  const sha = f.write(wt, { 'label.txt': 'OK\n' }, 'Label\n\nRegression-Test: none - only the button label changed');
  let step = 0;
  const { notices } = await f.run((prompt, n, tool) => {
    if (++step === 1) return { bash: `cd ${wt} && git push origin task/seq-1:dev` };
    assert.doesNotMatch(tool, /blocked/);
    f.state.tasks[0].status = 'review';
    return 'Delivered.';
  });
  assert.equal(notices.filter(x => x.includes('claims no test can cover it: only the button label changed')).length, 1, notices.join('\n'));
  assert.equal(f.remoteDev(), sha);
  assert.deepEqual(await f.owed(), {});
});

test('owed: a pause and an agent note do not drop the requirement; an unchecked handoff keeps it', options, async t => {
  const f = await fixture(t);
  f.sendBack(1);
  await f.run(() => 'Blocked.\nFACTORY_PAUSE');
  assert.deepEqual(await f.owed(), { 1: 11 });
  f.state.comments[1].push({ id: 12, author: 'pi', body: 'Blocked by a missing detail.', created_at: '' });
  const { notices } = await f.run(prompt => {
    assert.match(prompt, /Regression test required/);
    f.state.tasks[0].status = 'review';
    return 'Runtime-only change.';
  });
  assert.ok(notices.some(x => x.includes('without a checked regression test or exemption')), notices.join('\n'));
  assert.deepEqual(await f.owed(), { 1: 11 });
});

test('gated: a candidate without a test goes back before the review; the fixed one is reviewed and delivered', options, async t => {
  const f = await fixture(t, { review: {} });
  f.sendBack(1);
  const wt = f.worktree(1);
  let first, second;
  const { notices } = await f.run((prompt, n, tool) => {
    if (n === 1) { first = f.write(wt, FIX, 'Fix'); return `Committed.\nFACTORY_READY ${first}`; }
    if (n === 2) {
      assert.match(prompt, new RegExp(`Candidate ${first} of Brokan factory-fixture#1 was not accepted \\(attempt 1 of at most 3\\)`));
      assert.deepEqual(f.reviews(), [], 'no review is spent on it');
      second = f.write(wt, TEST, 'Test');
      return `Committed.\nFACTORY_READY ${second}`;
    }
    if (tool === undefined) { assert.match(prompt, /Independent review approved/); return { bash: `cd ${wt} && git push origin task/seq-1:dev` }; }
    assert.doesNotMatch(tool, /blocked/);
    f.state.tasks[0].status = 'review';
    return 'Delivered.';
  });
  assert.deepEqual(f.reviews().map(call => call.head), [second]);
  assert.match(f.reviews()[0].goal, /came back with the user's review feedback/);
  assert.equal(f.remoteDev(), second);
  assert.deepEqual(await f.owed(), {});
  assert.ok(notices.some(x => x.includes('1 handed off')), notices.join('\n'));
});

test('gated: an exemption is accepted and shown to the user; repeated candidates without either stop the task', options, async t => {
  const f = await fixture(t, { review: { repairs: 1 }, tasks: [{ id: 1, status: 'doing' }] });
  f.sendBack(1);
  const wt = f.worktree(1);
  const { notices, prompts } = await f.run((prompt, n) => `Committed.\nFACTORY_READY ${f.write(wt, { 'calc.mjs': `// ${n}\n` }, 'Fix')}`);
  assert.equal(prompts.length, 2);
  assert.ok(notices.some(x => x.includes('has no regression test for the user\'s feedback after 2 attempts')), notices.join('\n'));
  assert.deepEqual(f.reviews(), []);
  assert.equal(globalThis[guard.REGRESSION_GATE], undefined);
  const exempt = f.write(wt, { 'label.txt': 'OK\n' }, 'Label\n\nRegression-Test: none - only the button label changed');
  const second = await f.run((prompt, n, tool) => {
    if (n === 1) return `Committed.\nFACTORY_READY ${exempt}`;
    if (tool === undefined) return { bash: `cd ${wt} && git push origin task/seq-1:dev` };
    assert.doesNotMatch(tool, /blocked/);
    f.state.tasks[0].status = 'review';
    return 'Delivered.';
  });
  assert.ok(second.notices.some(x => x.includes('claims no test can cover it: only the button label changed')), second.notices.join('\n'));
  assert.equal(f.remoteDev(), exempt);
  assert.deepEqual(await f.owed(), {});
});

test('damaged list: the run does not start the task', options, async t => {
  const f = await fixture(t);
  f.sendBack(1);
  mkdirSync(join(f.agentDir, 'factory-regression'));
  writeFileSync(regression.owedPath(f.agentDir, project), 'broken');
  const { notices, prompts } = await f.run(() => assert.fail('must not start'), '/factory', false);
  assert.deepEqual(prompts, []);
  assert.ok(notices.some(x => x.includes('inspect it before continuing')), notices.join('\n'));
});

for (const [mode, fixed] of [['test', true], ['exempt', true], ['plain', false]]) {
  test(`parallel: a returned task prepared without a test is repaired (${mode}) or not delivered`, options, async t => {
    const f = await fixture(t, { parallel: true });
    f.sendBack(1);
    f.state.worker = (id, n) => n === 1 ? 'plain' : mode;
    const { notices, prompts } = await f.run((prompt, n, tool) => {
      const branch = `task/factory-${project}-1`;
      const wt = join(f.agentDir, 'factory-worktrees', project, '1');
      assert.match(prompt, /Factory parallel delivery/);
      if (tool === undefined) return { bash: `cd ${f.cwd} && git push origin ${branch}:dev` };
      assert.doesNotMatch(tool, /blocked/);
      const sha = f.git(f.cwd, 'rev-parse', branch);
      f.git(f.cwd, 'worktree', 'remove', '--force', wt);
      f.git(f.cwd, 'branch', '-D', branch);
      f.state.tasks[0].status = 'review';
      return `Verified.\nFACTORY_DELIVERED ${sha}`;
    }, '/factory parallel 2');
    assert.match(f.state.prompts[0], /Regression test required/);
    assert.match(f.state.prompts[1], /was not accepted \(attempt 1 of at most 3\)/);
    if (fixed) {
      assert.equal(prompts.length, 1, notices.join('\n'));
      assert.ok(notices.some(x => x.includes('1 handed off')), notices.join('\n'));
      assert.deepEqual(await f.owed(), {});
    } else {
      assert.deepEqual(prompts, []);
      assert.equal(f.state.prompts.length, 3);
      assert.ok(notices.some(x => x.includes('no regression test for the user\'s feedback after 3 attempts; not delivered')), notices.join('\n'));
      assert.deepEqual(await f.owed(), { 1: 11 });
    }
  });
}
