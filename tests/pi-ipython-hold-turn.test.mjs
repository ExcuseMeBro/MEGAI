import test from 'node:test';
import assert from 'node:assert/strict';
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { piPackageRoot } from './pi-package.mjs';

// megai#1686: in rpc hosts (T3 Code) the ipython extension keeps bash() jobs inside the visible run.
const EXT = fileURLToPath(new URL('../pi-config/agent/extensions/ipython', import.meta.url));
const KERNEL = process.env.PI_IPYTHON_PYTHON ?? join(homedir(), '.pi/agent/uh-kernel/venv/bin/python');
const root = piPackageRoot?.() ?? process.env.PI_PACKAGE_ROOT;
const typebox = [root && join(root, 'node_modules/typebox'), root && join(dirname(root), '../typebox'), root && join(dirname(root), 'typebox')]
  .find((p) => p && existsSync(join(p, 'package.json')));
const noTypebox = typebox ? false : 'typebox not found beside the Pi package';
const noKernel = noTypebox || (existsSync(KERNEL) ? false : `no ipython kernel at ${KERNEL}`);
const END_RULE = 'end the turn and wait for the notification';
const HOLD_RULE = 'Never end the turn while a `bash()` job you started for this request still runs';

let dir;
let seq = 0;
test.before(() => {
  if (noTypebox) return;
  dir = mkdtempSync(join(tmpdir(), 'ipy-hold-'));
  cpSync(EXT, join(dir, 'ext'), { recursive: true });
  mkdirSync(join(dir, 'node_modules'));
  symlinkSync(typebox, join(dir, 'node_modules/typebox'));
});
test.after(() => dir && rmSync(dir, { recursive: true, force: true }));

const sessions = [];
test.after(async () => { for (const s of sessions) await s.h.session_shutdown({}, s.ctx).catch(() => {}); });

async function load(mode, env) {
  const saved = process.env.PI_IPYTHON_HOLD_TURN;
  if (env === undefined) delete process.env.PI_IPYTHON_HOLD_TURN; else process.env.PI_IPYTHON_HOLD_TURN = env;
  try {
    const mod = await import(`${pathToFileURL(join(dir, 'ext/index.ts')).href}?n=${++seq}`);
    const h = {};
    let tool;
    mod.default({ on: (e, f) => (h[e] = f), registerTool: (t) => (tool = t), getActiveTools: () => ['ipython'], sendMessage: () => {} });
    const ctx = { mode, cwd: dir, isIdle: () => false, hasPendingMessages: () => false, hasUI: false };
    await h.session_start({}, ctx);
    const opts = { sections: {}, selectedTools: ['ipython'] };
    await h.before_agent_start({ systemPromptOptions: opts, systemPrompt: '' }, ctx);
    const s = { h, tool, ctx, mod, prompt: opts.sections.unharnessed };
    sessions.push(s);
    return s;
  } finally {
    if (saved === undefined) delete process.env.PI_IPYTHON_HOLD_TURN; else process.env.PI_IPYTHON_HOLD_TURN = saved;
  }
}
const settle = (s, extra = {}) => s.h.agent_before_settle({ entries: [], continue: false, ...extra }, s.ctx);
const settled = (s) => s.h.agent_settled({ aborted: false }, s.ctx);
async function settleAfterEnd(s) {
  // Wait for the job to end on its own; its end activity and completion notice arrive asynchronously.
  for (let i = 0; i < 120; i++) {
    const r = await settle(s);
    if (r?.entries?.[0]?.customType === 'async_bash_completion') return r;
    await settled(s);
    await new Promise((r) => setTimeout(r, 100));
  }
  return undefined;
}

test('prompt: rpc and PI_IPYTHON_HOLD_TURN=1 swap the end-turn rule; tui, print and =0 keep it', { skip: noTypebox }, async () => {
  const core = readFileSync(join(EXT, 'core.md'), 'utf8');
  assert.ok(core.includes(END_RULE), 'core.md still has the rule the swap targets');
  for (const [mode, env, held] of [['rpc', undefined, true], ['tui', undefined, false], ['print', undefined, false], ['rpc', '0', false], ['tui', '1', true]]) {
    const { prompt } = await load(mode, env);
    assert.equal(prompt.includes(HOLD_RULE), held, `${mode} env=${env}`);
    assert.equal(prompt.includes(END_RULE), !held, `${mode} env=${env}`);
  }
  const { mod } = await load('tui');
  const reworded = mod.promptFor('# x\n- keep this\n- Sleeping is bad: end the turn and wait for notifications.\n- and this', true);
  assert.ok(reworded.includes(HOLD_RULE), 'reworded core.md still gets the hold rule');
  assert.ok(reworded.includes('- keep this') && reworded.includes('- and this'));
  assert.doesNotMatch(reworded.replace(HOLD_RULE, ''), /end the turn/i, 'no leftover end-the-turn advice');
});

test('settle: rpc with no running job never holds', { skip: noKernel, timeout: 30000 }, async () => {
  const s = await load('rpc');
  await s.tool.execute('t0', { code: "r = await bash('true')\nprint(r.exit_code)" }, undefined, undefined, s.ctx);
  await new Promise((r) => setTimeout(r, 300)); // let the job's end activity arrive
  const r = await settle(s);
  assert.equal(r, undefined, JSON.stringify(r?.entries?.[0]?.customType));
});

test('settle: rpc holds a running job with capped visible nudges; tui unchanged', { skip: noKernel, timeout: 60000 }, async () => {
  for (const mode of ['rpc', 'tui']) {
    const s = await load(mode);
    await s.tool.execute('t1', { code: "h = bash('sleep 8')\nprint('started')" }, undefined, undefined, s.ctx);
    if (mode === 'rpc') {
      assert.equal(await settle(s, { continue: true }), undefined, 'no nudge when a continuation is already proposed');
      s.ctx.hasPendingMessages = () => true;
      assert.equal(await settle(s), undefined, 'no nudge when messages are queued');
      s.ctx.hasPendingMessages = () => false;
      for (let i = 0; i < 3; i++) {
        const r = await settle(s);
        assert.equal(r?.continue, true);
        assert.equal(r.entries[0].customType, 'async_bash_running');
        assert.equal(r.entries[0].display, true);
        assert.match(r.entries[0].content, /count:1/);
      }
      assert.equal(await settle(s), undefined, 'nudges in a row without a cell are capped');
      await s.tool.execute('t3', { code: 'print(h.poll())' }, undefined, undefined, s.ctx);
      assert.equal((await settle(s))?.continue, true, 'a cell in between (polling) is progress and restores the budget');
      await settled(s);
      assert.equal(await settle(s), undefined, 'a settled run clears the jobs that held it');
    } else {
      for (let i = 0; i < 4; i++) assert.equal(await settle(s), undefined);
    }
    const done = await settleAfterEnd(s); // the job ends after its cell -> a bash-done notice
    assert.equal(done?.continue, true, `${mode}: completion notice delivered once the job ended`);
    await settled(s);
    assert.equal(await settle(s), undefined, `${mode}: nothing holds after the job ended`);
  }
});

test('settle: a job left from an earlier run does not hold the next rpc run', { skip: noKernel, timeout: 60000 }, async () => {
  const s = await load('rpc');
  await s.tool.execute('t1', { code: "srv = bash('sleep 30', timeout=None)\nprint('started')" }, undefined, undefined, s.ctx);
  assert.equal((await settle(s))?.continue, true, 'held in the run that started it');
  await settled(s);
  assert.equal(await settle(s), undefined, 'next run is not held by the earlier job');
  await s.tool.execute('t2', { code: 'srv.kill()' }, undefined, undefined, s.ctx);
});
