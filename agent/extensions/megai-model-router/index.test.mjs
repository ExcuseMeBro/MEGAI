// node --test index.test.mjs  (Node strips the TypeScript types of index.ts)
// Drives the extension with a fake Pi API: every switch path, hard-off, Factory busy,
// manual picks and fallback when the target model cannot be selected.
import assert from 'node:assert/strict';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';

process.env.HOME = mkdtempSync(join(tmpdir(), 'router-test-')); // keeps the decision log out of the real home
const { default: router } = await import('./index.ts');
const BUSY = Symbol.for('megai.factory.busy');
const DS = { provider: 'opencode-go', id: 'deepseek-v4.1-flash' };

function harness({ argv = [], env = {}, setModel = () => true, busy = false, model = DS, thinking = 'high' } = {}) {
  process.argv = ['node', 'pi', ...argv];
  delete process.env.MEGAI_MODEL_ROUTER;
  delete process.env.MEGAI_FACTORY_PREP_WORKER;
  Object.assign(process.env, env);
  globalThis[BUSY] = busy ? () => true : undefined;
  const handlers = {};
  const notes = [];
  const st = { model, thinking, tokens: 0 };
  let command;
  const ctx = {
    get model() { return st.model; },
    modelRegistry: { find: (p, i) => (p === 'nope' ? undefined : { provider: p, id: i, contextWindow: p === 'openai-codex' ? 500_000 : 1_000_000 }) },
    getContextUsage: () => ({ tokens: st.tokens }),
    ui: { notify: m => notes.push(m), setStatus: () => {} },
  };
  const emit = async (name, event) => { for (const f of handlers[name] ?? []) await f(event, ctx); };
  const pi = {
    on: (name, f) => (handlers[name] ??= []).push(f),
    registerCommand: (_name, c) => { command = c; },
    getThinkingLevel: () => st.thinking,
    setThinkingLevel: level => { st.thinking = level; emit('thinking_level_select', { level }); },
    setModel: async m => {
      const ok = setModel(m);
      if (!ok) return false;
      st.model = { provider: m.provider, id: m.id };
      emit('thinking_level_select', { level: st.thinking }); // Pi clamps thinking during the switch
      queueMicrotask(() => emit('model_select', { model: m, source: 'set' }));
      return true;
    },
  };
  router(pi);
  return {
    st, notes, emit,
    prompt: text => emit('input', { text, source: 'interactive' }),
    route: args => command.handler(args, ctx),
    // a user action through /model or Ctrl+P
    userPick: async m => { st.model = m; await emit('model_select', { model: m, source: 'cycle' }); },
  };
}

const at = st => `${st.model.provider}/${st.model.id}:${st.thinking}`;

test('routes deep work to GPT and light questions back to DeepSeek', async () => {
  const h = harness();
  await h.prompt("payment webhook qo'sh");
  assert.equal(at(h.st), 'openai-codex/gpt-6.2-sol:high');
  await h.prompt('auth qanday ishlaydi?');
  assert.equal(at(h.st), 'opencode-go/deepseek-v4.1-flash:high', 'its own switch did not count as a manual pick');
});

for (const [name, opts] of [['CLI --model', { argv: ['--model', 'opencode-go/deepseek-v4.1-flash'] }],
  ['MEGAI_MODEL_ROUTER=0', { env: { MEGAI_MODEL_ROUTER: '0' } }],
  ['Factory worker', { env: { MEGAI_FACTORY_PREP_WORKER: '1' } }]]) {
  test(`${name}: hard off, and /route cannot turn it on`, async () => {
    const h = harness(opts);
    await h.prompt("payment webhook qo'sh");
    await h.route('auto');
    await h.prompt("payment webhook qo'sh");
    await h.route('deep');
    assert.equal(at(h.st), 'opencode-go/deepseek-v4.1-flash:high');
    assert.match(h.notes.at(-1), /disabled for this process/);
  });
}

test('Factory busy blocks prompt, command and settlement switches', async () => {
  const h = harness({ busy: true });
  await h.prompt("payment webhook qo'sh");
  await h.route('deep');
  assert.match(h.notes.at(-1), /Factory is working/);
  await h.emit('after_provider_response', { status: 402, headers: {} });
  await h.emit('agent_settled', {});
  assert.equal(at(h.st), 'opencode-go/deepseek-v4.1-flash:high');
});

test('a manual model pick turns routing off until /route auto', async () => {
  const h = harness();
  await h.userPick({ provider: 'opencode-go', id: 'deepseek-v4.1-flash' });
  await h.prompt("payment webhook qo'sh");
  assert.equal(h.st.model.provider, 'opencode-go');
  await h.route('auto');
  await h.prompt("payment webhook qo'sh");
  assert.equal(h.st.model.provider, 'openai-codex');
});

test('a manual thinking change right after a router switch still counts', async () => {
  const h = harness();
  await h.prompt("payment webhook qo'sh");
  h.st.thinking = 'low';
  await h.emit('thinking_level_select', { level: 'low' });
  await h.prompt('auth qanday ishlaydi?');
  assert.equal(at(h.st), 'openai-codex/gpt-6.2-sol:low');
});

test('an unavailable target falls back for the same prompt (false, throw)', async () => {
  for (const setModel of [m => m.provider !== 'openai-codex', m => { if (m.provider === 'openai-codex') throw new Error('auth'); return true; }]) {
    const h = harness({ setModel, model: { provider: 'other', id: 'm' } });
    await h.prompt("payment webhook qo'sh");
    assert.equal(at(h.st), 'opencode-go/deepseek-v4.1-flash:high');
    await h.prompt("yangi ekran yarat");
    assert.equal(h.st.model.provider, 'opencode-go', 'GPT stays in cooldown');
  }
});

test('a failing provider moves the settled session to the fallback tier', async () => {
  const h = harness();
  await h.prompt("payment webhook qo'sh");
  await h.emit('after_provider_response', { status: 429, headers: { 'retry-after': '120' } });
  await h.emit('agent_settled', {});
  assert.equal(h.st.model.provider, 'opencode-go');
  assert.match(h.notes.at(-1), /is failing/);
});

test('/route pins a tier', async () => {
  const h = harness();
  await h.route('critical');
  assert.equal(at(h.st), 'openai-codex/gpt-6.2-sol:xhigh');
  await h.prompt('auth qanday ishlaydi?');
  assert.equal(at(h.st), 'openai-codex/gpt-6.2-sol:xhigh', 'pinned: prompts do not move it');
});
