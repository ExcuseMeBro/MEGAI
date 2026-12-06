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
    if (held) assert.match(opts.sections.rpc_host, /async is forced[\s\S]*ONE message[\s\S]*acp_delegate_wait again[\s\S]*Stop no longer kills/);
  }
  const s = await load('rpc');
  const bare = {};
  assert.equal(await s.h.before_agent_start(bare, s.ctx), undefined, 'never returns systemPrompt');
  assert.match(bare.systemPromptOptions.sections.rpc_host, /megai-task-resources slot -t <seconds> -- CMD/, 'missing sections are created in place');
  const noDelegate = { systemPromptOptions: { sections: {}, selectedTools: ['read', 'ipython'] } };
  await s.h.before_agent_start(noDelegate, s.ctx);
  assert.doesNotMatch(noDelegate.systemPromptOptions.sections.rpc_host, /acp_delegate/, 'no delegate advice without the tool');
  assert.match(noDelegate.systemPromptOptions.sections.rpc_host, /megai-task-resources slot -t <seconds> -- CMD/);
  assert.match(noDelegate.systemPromptOptions.sections.rpc_host, /busy shared lock or slot: wait inside the turn/);
});

// Captured from a real `pi --mode rpc` run with billion-context 0.1.217 (megai#1686 E2E).
const REAL_LAUNCH = { toolName: 'acp_delegate', input: { agent: 'oracle', async: true, task: 'Reply with exactly the word PONG and nothing else.' },
  content: [{ type: 'text', text: 'Delegated to **oracle** (runId `del_mx8z1pfy_fwam`).\nTask: Reply with exactly the word PONG and nothing else.\nRunning in the background at `/tmp`.' }],
  details: { kind: 'delegate', agent: 'oracle', runId: 'del_mx8z1pfy_fwam', task: 'Reply with exactly the word PONG and nothing else.', status: 'running' } };
const REAL_NOTICE = { role: 'user', content: [{ type: 'text', text: '[acp_delegate completed] **oracle** (runId `del_mx8z1pfy_fwam`) — usage summary\n── Session delegate usage (excluded from main totals) ──' }] };

test('rpc: real acp_delegate launch result and completion notice', async () => {
  const s = await load('rpc');
  await s.h.tool_result(REAL_LAUNCH, s.ctx);
  assert.match((await settle(s)).entries[0].content, /del_mx8z1pfy_fwam/);
  await s.h.message_end({ message: REAL_NOTICE }, s.ctx);
  assert.equal(await settle(s), undefined);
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
  await delegate(s, 'del_a_1', 'pending', { runId: 'del_a_1' }, 'acp_delegate_wait');
  assert.equal((await settle(s))?.continue, true, 'an unknown status keeps the run pending');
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
  for (let i = 0; i < 130; i++) {
    await delegate(max, 'del_m_1', 'running', { runId: 'del_m_1' }, 'acp_delegate_wait');
    if ((await settle(max))?.continue) n++;
  }
  assert.equal(n, 120, 'per-run maximum (120 waits of 300 s)');

  const tui = await load('tui');
  await delegate(tui, 'del_t_1', 'running');
  assert.equal(await settle(tui), undefined);
});

test('rpc: a forced prompt gets the rule appended (sections are not rendered then)', async () => {
  const s = await load('rpc');
  const r = await s.h.before_agent_start({ systemPromptOptions: { forceSystemPrompt: 'base', sections: {} }, systemPrompt: 'base' }, s.ctx);
  assert.match(r.systemPrompt, /^base\n\n<rpc_host>/);
  assert.match(r.systemPrompt, /megai-task-resources slot -t <seconds> -- CMD/);
});

test('rpc: a wait adopts a still-running run of an earlier request; errors and unknown ids neither hold nor count as progress', async () => {
  const s = await load('rpc');
  await delegate(s, 'del_old_1', 'running');
  await s.h.agent_settled({}, s.ctx);
  assert.equal(await settle(s), undefined, 'a new request does not hold for an old run by itself');
  await delegate(s, 'del_old_1', 'running', { runId: 'del_old_1' }, 'acp_delegate_wait');
  assert.match((await settle(s)).entries[0].content, /del_old_1/, 'waiting on a run that survived Stop holds the turn (megai#1819)');
  await delegate(s, 'del_old_1', 'completed', { runId: 'del_old_1' }, 'acp_delegate_wait');
  assert.equal(await settle(s), undefined);
  await delegate(s, 'del_old_2', 'running', { runId: 'del_old_2' }, 'acp_delegate_cancel');
  assert.equal(await settle(s), undefined, 'a cancel never joins the hold');

  const b = await load('rpc');
  await delegate(b, 'del_p_1', 'running');
  const results = [];
  for (let i = 0; i < 5; i++) {
    await b.h.tool_result({ toolName: 'acp_delegate_wait', input: { runId: 'del_typo' }, details: { kind: 'delegate' } }, b.ctx);
    await b.h.tool_result({ toolName: 'acp_delegate_wait', input: { runId: 'del_p_1' }, isError: true, details: { kind: 'delegate', runId: 'del_p_1', status: 'running' } }, b.ctx);
    results.push((await settle(b))?.continue === true);
  }
  assert.deepEqual(results, [true, true, true, false, false], 'failed or unknown waits do not reset the in-row budget');
});

test('rpc: a recovery notice with the result header releases the run', async () => {
  const s = await load('rpc');
  await delegate(s, 'del_r_1', 'running');
  await s.h.message_end({ message: { role: 'toolResult', content: [{ type: 'text', text: 'other output\n\nRecovery notice:\nDelegate **oracle** (runId `del_r_1`) completed (exit 0)\n\nFull result: /tmp/r.md' }] } }, s.ctx);
  assert.equal(await settle(s), undefined);
});

// megai#1819: a blocking delegate kept the parent in one tool call for up to 80 min (user messages unread,
// Stop killed the child with exit 143), so a held session runs delegates async and waits in bounded slices.
test('rpc: acp_delegate runs in the background and waits are bounded slices; tui and other tools unchanged (megai#1819)', async () => {
  const s = await load('rpc');
  const call = { toolName: 'acp_delegate', input: { agent: 'oracle', task: 't' } };
  await s.h.tool_call(call, s.ctx);
  assert.equal(call.input.async, true, 'default becomes async');
  const explicit = { toolName: 'acp_delegate', input: { agent: 'oracle', task: 't', async: false } };
  await s.h.tool_call(explicit, s.ctx);
  assert.equal(explicit.input.async, true, 'explicit sync becomes async');
  const timeouts = [[undefined, s.mod.WAIT_MS], [10000, s.mod.WAIT_MS], [30, s.mod.WAIT_MS], [120, 120], [90000, 90000], [300000, s.mod.WAIT_MS]];
  for (const [given, want] of timeouts) {
    const w = { toolName: 'acp_delegate_wait', input: { runId: 'del_w_1', ...(given === undefined ? {} : { timeout: given }) } };
    await s.h.tool_call(w, s.ctx);
    assert.equal(w.input.timeout, want, `timeout ${given}`);
  }
  assert.equal(s.mod.WAIT_MS, 180000);
  const other = { toolName: 'bash', input: { command: 'ls' } };
  await s.h.tool_call(other, s.ctx);
  assert.deepEqual(other.input, { command: 'ls' });
  const tui = await load('tui');
  const tc = { toolName: 'acp_delegate', input: { agent: 'oracle', task: 't' } };
  await tui.h.tool_call(tc, tui.ctx);
  assert.equal(tc.input.async, undefined, 'tui keeps its own default');
  const tw = { toolName: 'acp_delegate_wait', input: { runId: 'x' } };
  await tui.h.tool_call(tw, tui.ctx);
  assert.equal(tw.input.timeout, undefined, 'tui wait unchanged');
});

// Text of billion-context 0.1.217's acp_delegate_wait timeout result.
const REAL_WAIT_TIMEOUT = 'Wait timed out after 180s \u2014 delegate `del_w_2` is still running in the background. Do NOT keep waiting or retry; go do other work now. A completion notification (with the result file path) will be injected into the chat when it finishes.';

test('rpc: a wait slice that ends early tells the model to wait again; finished results and tui are untouched', async () => {
  const s = await load('rpc');
  await delegate(s, 'del_w_2', 'running');
  const ev = (status, text, extra = {}) => ({ toolName: 'acp_delegate_wait', input: { runId: 'del_w_2' }, content: [{ type: 'text', text }], details: { kind: 'delegate', agent: 'worker', runId: 'del_w_2', task: 't', status }, ...extra });
  const r = await s.h.tool_result(ev('running', REAL_WAIT_TIMEOUT), s.ctx);
  assert.doesNotMatch(r.content[0].text, /Do NOT keep waiting/);
  assert.match(r.content[0].text, /del_w_2[\s\S]*acp_delegate_wait\(\{ runId: "del_w_2" \}\) again[\s\S]*Do not end the turn/);
  assert.equal((await settle(s))?.continue, true, 'still held');
  assert.equal(await s.h.tool_result(ev('completed', 'Delegate **worker** (runId `del_w_2`) completed (exit 0)'), s.ctx), undefined, 'a result passes through');
  assert.equal(await s.h.tool_result(ev('running', REAL_WAIT_TIMEOUT, { isError: true }), s.ctx), undefined);
  assert.equal(await settle(s), undefined);
  const tui = await load('tui');
  assert.equal(await tui.h.tool_result(ev('running', REAL_WAIT_TIMEOUT), tui.ctx), undefined);
});
