import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath, pathToFileURL } from 'node:url';

// megai#1686: in rpc hosts (T3 Code) async acp_delegate runs keep the visible run open.
const EXT = fileURLToPath(new URL('../pi-config/agent/extensions/megai-rpc-hold/index.ts', import.meta.url));
let seq = 0;

async function load(mode, env) {
  const saved = process.env.MEGAI_RPC_HOLD;
  if (env === undefined) delete process.env.MEGAI_RPC_HOLD; else process.env.MEGAI_RPC_HOLD = env;
  try {
    const mod = await import(`${pathToFileURL(EXT).href}?n=${++seq}`);
    const h = {};
    mod.default({ on: (e, f) => (h[e] = f) });
    const ctx = { mode, hasPendingMessages: () => false };
    await h.session_start({}, ctx);
    return { h, ctx, mod };
  } finally {
    if (saved === undefined) delete process.env.MEGAI_RPC_HOLD; else process.env.MEGAI_RPC_HOLD = saved;
  }
}
const settle = (s, extra = {}) => s.h.agent_before_settle({ outcome: 'completed', entries: [], continue: false, ...extra }, s.ctx);
const delegate = (s, runId, status, input = {}, toolName = 'acp_delegate') =>
  s.h.tool_result({ toolName, input, details: { kind: 'delegate', agent: 'reviewer', runId, task: 't', status } }, s.ctx);

test('prompt: rpc and MEGAI_RPC_HOLD=1 add the rule; tui, print and =0 do not', async () => {
  for (const [mode, env, held] of [['rpc', undefined, true], ['tui', undefined, false], ['print', undefined, false], ['rpc', '0', false], ['tui', '1', true]]) {
    const s = await load(mode, env);
    const opts = { sections: {} };
    await s.h.before_agent_start({ systemPromptOptions: opts, systemPrompt: '' }, s.ctx);
    assert.equal(Boolean(opts.sections.rpc_host), held, `${mode} env=${env}`);
    if (held) assert.match(opts.sections.rpc_host, /acp_delegate_wait/);
  }
});

test('rpc: a running async delegate continues the run with a visible message until it ends', async () => {
  const s = await load('rpc');
  assert.equal(await settle(s), undefined, 'nothing started: no nudge');
  await delegate(s, 'del_a_1', 'running');
  const r = await settle(s);
  assert.equal(r.continue, true);
  assert.equal(r.entries[0].customType, 'megai-rpc-hold');
  assert.equal(r.entries[0].display, true);
  assert.match(r.entries[0].content, /del_a_1/);
  assert.match(r.entries[0].content, /acp_delegate_wait/);
  // A wait timeout reports status "running": still held, and the in-row budget resets.
  for (let i = 0; i < 5; i++) {
    await delegate(s, 'del_a_1', 'running', { runId: 'del_a_1' }, 'acp_delegate_wait');
    assert.equal((await settle(s))?.continue, true, `wait timeout ${i}`);
  }
  await delegate(s, 'del_a_1', 'completed', { runId: 'del_a_1' }, 'acp_delegate_wait');
  assert.equal(await settle(s), undefined, 'finished: the run may end');
});

test('rpc: notifications, cancel and failure end a run; sync delegates never hold', async () => {
  const s = await load('rpc');
  await delegate(s, 'del_b_1', 'queued');
  await delegate(s, 'del_b_2', 'running');
  await delegate(s, 'del_b_3', 'running');
  await delegate(s, 'del_s_1', 'running', { async: false });
  await s.h.message_end({ message: { role: 'custom', content: '[acp_delegate completed] **reviewer** (runId `del_b_1`, exit 0)\nresult: /tmp/x' } }, s.ctx);
  await s.h.message_end({ message: { role: 'assistant', content: [{ type: 'text', text: '[acp_delegate FAILED ⚠️] **x** (runId `del_b_2`, exit 1)' }] } }, s.ctx);
  let r = await settle(s);
  assert.match(r.entries[0].content, /del_b_2/, 'an assistant quoting a notice does not end the run');
  assert.doesNotMatch(r.entries[0].content, /del_b_1|del_s_1/);
  await s.h.message_end({ message: { role: 'user', content: [{ type: 'text', text: '[acp_delegate FAILED ⚠️] **x** (runId `del_b_2`, exit 1)' }] } }, s.ctx);
  await delegate(s, 'del_b_3', 'cancelled', { runId: 'del_b_3' }, 'acp_delegate_cancel');
  assert.equal(await settle(s), undefined);
});

test('rpc: bounded, yields to other continuations and errors; tui unchanged; settled resets', async () => {
  const s = await load('rpc');
  await delegate(s, 'del_c_1', 'running');
  assert.equal(await settle(s, { continue: true }), undefined, 'another handler already continues');
  assert.equal(await settle(s, { outcome: 'error' }), undefined, 'errored run is not continued');
  s.ctx.hasPendingMessages = () => true;
  assert.equal(await settle(s), undefined, 'queued input comes first');
  s.ctx.hasPendingMessages = () => false;
  const results = [];
  for (let i = 0; i < 5; i++) results.push((await settle(s))?.continue === true);
  assert.deepEqual(results, [true, true, true, false, false], 'three nudges in a row without a delegate call');
  await s.h.agent_settled({}, s.ctx);
  assert.equal(await settle(s), undefined, 'a new run does not hold for an old run');

  const max = await load('rpc');
  await delegate(max, 'del_m_1', 'running');
  let n = 0;
  for (let i = 0; i < max.mod.NUDGES_MAX + 10; i++) {
    await delegate(max, 'del_m_1', 'running', { runId: 'del_m_1' }, 'acp_delegate_wait');
    if ((await settle(max))?.continue) n++;
  }
  assert.equal(n, max.mod.NUDGES_MAX, 'per-run maximum');

  const tui = await load('tui');
  await delegate(tui, 'del_t_1', 'running');
  assert.equal(await settle(tui), undefined);
});
