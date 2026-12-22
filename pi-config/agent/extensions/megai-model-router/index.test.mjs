// node --test index.test.mjs  (Node strips the TypeScript types of index.ts)
// Drives the extension with a fake Pi API: every switch path, hard-off, Factory busy,
// manual picks and fallback when the target model cannot be selected.
// Hermetic: the config comes from MEGAI_ROUTER_CONFIG (DEFAULT_CONFIG unless a test says otherwise),
// never from the config.json installed next to index.ts, and each harness gets its own health state dir.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { DEFAULT_CONFIG } from './router-core.mjs';

process.env.HOME = mkdtempSync(join(tmpdir(), 'router-test-')); // keeps the decision log out of the real home
mkdirSync(join(process.env.HOME, '.pi/agent/prompts'), { recursive: true });
writeFileSync(join(process.env.HOME, '.pi/agent/prompts/big.md'), 'x'.repeat(200_000)); // ~50K tokens once expanded
// Pi's saved per-model thinking level (applied by Pi itself when that model is selected)
writeFileSync(join(process.env.HOME, '.pi/agent/settings.json'), JSON.stringify({ modelThinkingLevels: { 'openai-codex/gpt-6.2-sol': 'medium' } }));
const PROJECT = mkdtempSync(join(tmpdir(), 'router-project-'));
mkdirSync(join(PROJECT, '.pi/prompts'), { recursive: true });
writeFileSync(join(PROJECT, '.pi/prompts/proj.md'), 'x'.repeat(200_000));
writeFileSync(join(PROJECT, '.pi/prompts/rep.md'), 'Check: $1\n'.repeat(15)); // short template that repeats its argument
writeFileSync(join(PROJECT, '.pi/prompts/args.md'), 'Check: ${ARGUMENTS:-none}\n'.repeat(15));
writeFileSync(join(PROJECT, '.pi/prompts/hidden.md'), 'x'.repeat(200_000)); // on disk, but Pi did not load it (untrusted)
execFileSync('mkfifo', [join(PROJECT, '.pi/prompts/pipe.md')]);
writeFileSync(join(PROJECT, '.pi/prompts/odd.md'), '${1-' + ' $1'.repeat(15) + ' }'); // not a Pi form: every $1 still expands
const prompt = (name, path, source = 'prompt') => ({ name, source, sourceInfo: { path, source: 'local', scope: 'project', origin: 'top-level' } });
// What pi.getCommands() lists: only templates Pi loaded.
const COMMANDS = [
  prompt('big', join(process.env.HOME, '.pi/agent/prompts/big.md')),
  ...['proj', 'rep', 'args', 'pipe', 'odd', 'gone'].map(n => prompt(n, join(PROJECT, `.pi/prompts/${n}.md`))), // gone.md: loaded, then deleted
];
const configFile = (config) => { const f = join(mkdtempSync(join(tmpdir(), 'router-config-')), 'config.json'); writeFileSync(f, JSON.stringify(config)); return f; };
const DEFAULT_CONFIG_FILE = configFile(DEFAULT_CONFIG);
const { default: router } = await import('./index.ts');
const BUSY = Symbol.for('megai.factory.busy');
const SWITCHING = Symbol.for('megai.router.switching');
const DS_LEVELS = { off: null, minimal: null, low: 'low', medium: null, high: 'high', xhigh: null, max: 'max' };
const DS = { provider: 'opencode-go', id: 'deepseek-v4.1-flash' };

test('no hooks or commands without an explicit router opt-in', () => {
  for (const setting of [undefined, '0', 'off', 'false', 'typo']) {
    if (setting === undefined) delete process.env.MEGAI_MODEL_ROUTER;
    else process.env.MEGAI_MODEL_ROUTER = setting;
    router(new Proxy({}, { get: (_, key) => assert.fail(`unexpected Pi access: ${String(key)}`) }));
  }
});

function harness({ argv = [], env = {}, setModel = () => true, busy = false, model = DS, thinking = 'high', idle = true, saved = false, cwd,
  config = DEFAULT_CONFIG_FILE, stateDir = mkdtempSync(join(tmpdir(), 'router-state-')) } = {}) {
  process.argv = ['node', 'pi', ...argv];
  process.env.MEGAI_MODEL_ROUTER = '1';
  delete process.env.MEGAI_FACTORY_PREP_WORKER;
  process.env.MEGAI_ROUTER_CONFIG = config;
  process.env.MEGAI_ROUTER_STATE_DIR = stateDir;
  Object.assign(process.env, env);
  globalThis[BUSY] = busy ? () => true : undefined;
  const handlers = {};
  const notes = [];
  const st = { model, thinking, tokens: 0, idle };
  let command;
  const ctx = {
    get model() { return st.model; },
    modelRegistry: { find: (p, i) => (p === 'nope' ? undefined : { provider: p, id: i, reasoning: true,
      contextWindow: p === 'openai-codex' ? 500_000 : 1_000_000, thinkingLevelMap: p === 'opencode-go' ? DS_LEVELS : undefined }) },
    cwd,
    isIdle: () => st.idle,
    getContextUsage: () => ({ tokens: st.tokens }),
    ui: { notify: m => notes.push(m), setStatus: () => {} },
  };
  const emit = async (name, event) => { for (const f of handlers[name] ?? []) await f(event, ctx); };
  const pi = {
    on: (name, f) => (handlers[name] ??= []).push(f),
    registerCommand: (_name, c) => { command = c; },
    getCommands: () => COMMANDS,
    getThinkingLevel: () => st.thinking,
    setThinkingLevel: level => { if (level === st.thinking) return; st.thinking = level; emit('thinking_level_select', { level }); },
    setModel: async m => {
      const ok = await setModel(m);
      if (!ok) return false;
      st.model = { provider: m.provider, id: m.id };
      // Pi applies a saved per-model thinking level when it selects that model.
      if (saved && `${m.provider}/${m.id}` === 'openai-codex/gpt-6.2-sol' && st.thinking !== 'medium') { st.thinking = 'medium'; emit('thinking_level_select', { level: 'medium' }); }
      // Pi clamps an unsupported thinking level during the switch (deepseek has no xhigh).
      if (m.thinkingLevelMap && m.thinkingLevelMap[st.thinking] == null) { st.thinking = 'high'; emit('thinking_level_select', { level: 'high' }); }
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
    userPick: async (m, source = 'cycle') => { st.model = m; await emit('model_select', { model: m, source }); },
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
  ['CLI --models', { argv: ['--models', 'opencode-go/deepseek-v4.1-flash'] }],
  ['CLI --models=', { argv: ['--models=opencode-go/*'] }],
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

const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; };

test('a router switch in flight holds the Factory reservation until it lands', async () => {
  const gate = deferred();
  const h = harness({ setModel: () => gate.promise });
  const pending = h.prompt("payment webhook qo'sh");
  await new Promise(r => setImmediate(r));
  assert.ok(globalThis[SWITCHING] instanceof Promise, 'Factory start awaits this');
  gate.resolve(true);
  await pending;
  assert.equal(globalThis[SWITCHING], undefined);
  assert.equal(h.st.model.provider, 'openai-codex');
});

test('a manual thinking change during a pending switch wins and stops routing', async () => {
  const gate = deferred();
  const h = harness({ setModel: () => gate.promise, thinking: 'medium' });
  const pending = h.prompt("payment webhook qo'sh");
  await new Promise(r => setImmediate(r));
  h.st.thinking = 'low';
  await h.emit('thinking_level_select', { level: 'low' });
  gate.resolve(true);
  await pending;
  assert.equal(h.st.thinking, 'low', 'the router did not overwrite it');
  await h.prompt('auth qanday ishlaydi?');
  assert.equal(h.st.model.provider, 'openai-codex', 'routing is manual now');
});

test('a prompt while a run is active is not routed', async () => {
  const h = harness({ idle: false });
  await h.prompt("payment webhook qo'sh");
  assert.equal(h.st.model.provider, 'opencode-go');
});

test('a provider that recovers before settling keeps the session', async () => {
  const h = harness();
  await h.prompt("payment webhook qo'sh");
  for (const status of [503, 502, 500]) await h.emit('after_provider_response', { status, headers: {} });
  await h.emit('message_end', { message: { role: 'assistant', provider: 'openai-codex', stopReason: 'stop' } }); // a completed answer
  await h.emit('agent_settled', {});
  assert.equal(h.st.model.provider, 'openai-codex');
});

test('an expanded prompt template counts toward the context fit', async () => {
  const h = harness();
  await h.prompt("payment webhook qo'sh");
  h.st.tokens = 390_000; // fits GPT (425K) alone, not with the ~50K template
  await h.prompt('/big');
  assert.equal(h.st.model.provider, 'opencode-go');
});

test('critical thinking is kept for a following deep prompt', async () => {
  const h = harness();
  await h.route('auto');
  await h.prompt('run a security audit of the api');
  assert.equal(at(h.st), 'openai-codex/gpt-6.2-sol:xhigh');
  await h.prompt('implement a payment webhook');
  assert.equal(at(h.st), 'openai-codex/gpt-6.2-sol:xhigh');
});

test('/route with an inherited property name does nothing harmful', async () => {
  const h = harness();
  await h.route('constructor');
  await h.route('__proto__');
  assert.equal(h.st.model.provider, 'opencode-go');
  assert.match(h.notes.at(-1), /^Router auto/);
});

test('overlapping switches: the second is refused and the reservation stays owned', async () => {
  const gate = deferred();
  const h = harness({ setModel: () => gate.promise });
  const pending = h.prompt("payment webhook qo'sh");
  await new Promise(r => setImmediate(r));
  const reservation = globalThis[SWITCHING];
  await h.route('fast');
  assert.match(h.notes.at(-1), /already in progress/);
  assert.equal(globalThis[SWITCHING], reservation, 'the second switch did not replace or clear it');
  gate.resolve(true);
  await pending;
  assert.equal(globalThis[SWITCHING], undefined);
  assert.equal(at(h.st), 'openai-codex/gpt-6.2-sol:high');
});

test('a model picked during a pending switch wins over the late commit', async () => {
  const gate = deferred();
  const h = harness({ setModel: () => gate.promise });
  const pending = h.prompt("payment webhook qo'sh");
  await new Promise(r => setImmediate(r));
  await h.userPick({ provider: 'openai-codex', id: 'gpt-6.1-terra' });
  gate.resolve(true);
  await pending;
  assert.equal(`${h.st.model.provider}/${h.st.model.id}`, 'openai-codex/gpt-6.1-terra');
  await h.prompt('auth qanday ishlaydi?');
  assert.equal(h.st.model.id, 'gpt-6.1-terra', 'routing is manual now');
});

test("Pi's saved per-model thinking level is not a manual pick", async () => {
  const h = harness({ saved: true });
  await h.prompt("payment webhook qo'sh");
  assert.equal(at(h.st), 'openai-codex/gpt-6.2-sol:high');
  await h.prompt('auth qanday ishlaydi?');
  assert.equal(h.st.model.provider, 'opencode-go', 'still routing');
});

test('a failure is charged to the provider that sent the request', async () => {
  const h = harness();
  await h.prompt("payment webhook qo'sh");
  await h.emit('before_provider_request', {});           // sent on GPT
  h.st.model = DS;                                         // the session moved before the answer arrived
  await h.emit('after_provider_response', { status: 429, headers: {} });
  await h.prompt("payment webhook qo'sh");
  assert.equal(h.st.model.provider, 'opencode-go', 'GPT is in cooldown, DeepSeek is not');
});

test('templates Pi lists count toward the fit; files it did not load and FIFOs are never read', { timeout: 5000 }, async () => {
  for (const [cmd, tokens, provider] of [['/proj', 390_000, 'opencode-go'], ['/hidden', 400_000, 'openai-codex'], ['/pipe', 400_000, 'openai-codex']]) {
    const h = harness({ cwd: PROJECT });
    await h.prompt("payment webhook qo'sh");
    h.st.tokens = tokens;
    await h.prompt(cmd);
    assert.equal(h.st.model.provider, provider, cmd);
  }
});

test('a failed switch (false or throw) never overrides a model picked meanwhile', async () => {
  for (const fail of [() => false, () => { throw new Error('auth'); }]) {
    const gate = deferred();
    const h = harness({ setModel: async m => (m.id === 'gpt-6.2-sol' ? (await gate.promise, fail()) : true) });
    const pending = h.prompt("payment webhook qo'sh");
    await new Promise(r => setImmediate(r));
    await h.userPick({ provider: 'openai-codex', id: 'gpt-6.1-terra' });
    gate.resolve();
    await pending;
    assert.equal(`${h.st.model.provider}/${h.st.model.id}`, 'openai-codex/gpt-6.1-terra', 'no fallback to DeepSeek');
    await h.prompt('auth qanday ishlaydi?');
    assert.equal(h.st.model.id, 'gpt-6.1-terra', 'routing is manual now');
  }
});

test('a quota error inside the stream moves the settled session to the fallback', async () => {
  const h = harness();
  await h.prompt("payment webhook qo'sh");
  await h.emit('after_provider_response', { status: 200, headers: {} });
  await h.emit('message_end', { message: { role: 'assistant', provider: 'openai-codex', stopReason: 'error', errorMessage: 'You have hit your ChatGPT usage limit' } });
  await h.emit('agent_settled', {});
  assert.equal(h.st.model.provider, 'opencode-go');
  await h.prompt("payment webhook qo'sh");
  assert.equal(h.st.model.provider, 'opencode-go', 'the following prompt does not retry GPT');
});

test('a manual thinking pick while a clamping switch is pending is not taken for the clamp', async () => {
  const gate = deferred();
  const h = harness({ setModel: () => gate.promise, model: { provider: 'openai-codex', id: 'gpt-6.2-sol' }, thinking: 'xhigh' });
  await h.route('auto');
  const pending = h.prompt('auth qanday ishlaydi?'); // GPT xhigh -> DeepSeek: Pi will clamp to high
  await new Promise(r => setImmediate(r));
  h.st.thinking = 'low';
  await h.emit('thinking_level_select', { level: 'low' });
  gate.resolve(true);
  await pending;
  assert.equal(h.st.thinking, 'low', 'the user level survives');
  await h.prompt("payment webhook qo'sh");
  assert.equal(h.st.model.provider, 'opencode-go', 'routing is manual now');
});

test('a template that repeats its argument counts every copy toward the fit', async () => {
  for (const name of ['rep', 'args', 'odd']) {
    const h = harness({ cwd: PROJECT });
    await h.prompt("payment webhook qo'sh");
    h.st.tokens = 390_000;
    await h.prompt(`/${name} ${'a'.repeat(40_000)}`); // 10K tokens x 15 copies
    assert.equal(h.st.model.provider, 'opencode-go', name);
  }
});

test('cycling to the pending target is a manual pick that survives a failed switch', async () => {
  const gate = deferred();
  const h = harness({ setModel: async m => (m.id === 'gpt-6.2-sol' ? (await gate.promise, false) : true) });
  const pending = h.prompt("payment webhook qo'sh");
  await new Promise(r => setImmediate(r));
  await h.userPick({ provider: 'openai-codex', id: 'gpt-6.2-sol' }, 'cycle');
  gate.resolve();
  await pending;
  assert.equal(h.st.model.id, 'gpt-6.2-sol', 'no fallback over the pick');
  await h.prompt('auth qanday ishlaydi?');
  assert.equal(h.st.model.id, 'gpt-6.2-sol', 'routing is manual now');
});

test('a second pick made while the first is being restored wins', async () => {
  const gates = [deferred(), deferred()];
  let calls = 0;
  const h = harness({ setModel: () => (calls++ < 2 ? gates[calls - 1].promise : true) });
  const pending = h.prompt("payment webhook qo'sh");
  await new Promise(r => setImmediate(r));
  await h.userPick({ provider: 'openai-codex', id: 'gpt-6.1-terra' });
  gates[0].resolve(true);                                  // the router's commit lands late; restoring terra is pending
  await new Promise(r => setImmediate(r));
  await h.userPick({ provider: 'openai-codex', id: 'gpt-6.1-sol' });
  gates[1].resolve(true);                                  // the terra restoration lands after the second pick
  await pending;
  assert.equal(h.st.model.id, 'gpt-6.1-sol');
});

test('an HTTP 429 and its final stream error are charged once (Retry-After kept)', async () => {
  const realNow = Date.now; let offset = 0;
  Date.now = () => realNow() + offset;
  try {
    const h = harness();
    await h.prompt("payment webhook qo'sh");
    await h.emit('before_provider_request', {});
    await h.emit('after_provider_response', { status: 429, headers: { 'retry-after': '60' } });
    await h.emit('message_end', { message: { role: 'assistant', provider: 'openai-codex', stopReason: 'error', errorMessage: '429 usage limit reached' } });
    await h.emit('agent_settled', {});
    assert.equal(h.st.model.provider, 'opencode-go');
    offset = 61_000;
    await h.prompt("payment webhook qo'sh");
    assert.equal(h.st.model.provider, 'openai-codex', 'eligible again after Retry-After, not 10 minutes');
  } finally { Date.now = realNow; }
});

test('a loaded template whose file is gone is budgeted, not counted as empty', async () => {
  const h = harness({ cwd: PROJECT });
  await h.prompt("payment webhook qo'sh");
  h.st.tokens = 410_000;
  await h.prompt('/gone');
  assert.equal(h.st.model.provider, 'opencode-go');
});

test('after an HTTP retry succeeds, a stream auth error still counts', async () => {
  const h = harness();
  await h.prompt("payment webhook qo'sh");
  await h.emit('before_provider_request', {});
  await h.emit('after_provider_response', { status: 503, headers: {} });
  await h.emit('after_provider_response', { status: 200, headers: {} });
  await h.emit('message_end', { message: { role: 'assistant', provider: 'openai-codex', stopReason: 'error', errorMessage: 'Codex error: invalid_api_key' } });
  await h.emit('agent_settled', {});
  assert.equal(h.st.model.provider, 'opencode-go');
});

test('a second thinking pick made during the restoration wins', async () => {
  const gates = [deferred(), deferred()];
  let calls = 0;
  const h = harness({ setModel: () => (calls++ < 2 ? gates[calls - 1].promise : true) });
  const pending = h.prompt("payment webhook qo'sh");
  await new Promise(r => setImmediate(r));
  await h.userPick({ provider: 'openai-codex', id: 'gpt-6.1-terra' });
  h.st.thinking = 'low'; await h.emit('thinking_level_select', { level: 'low' });
  gates[0].resolve(true);
  await new Promise(r => setImmediate(r));
  h.st.thinking = 'max'; await h.emit('thinking_level_select', { level: 'max' });
  gates[1].resolve(true);
  await pending;
  assert.equal(h.st.thinking, 'max');
});

test('a quota cooldown recorded in one session is skipped by a new session', async () => {
  const stateDir = mkdtempSync(join(tmpdir(), 'router-state-'));
  const a = harness({ stateDir });
  await a.prompt("payment webhook qo'sh");
  await a.emit('before_provider_request', {});
  await a.emit('after_provider_response', { status: 429, headers: { 'retry-after': String(3 * 86400) } });
  const saved = JSON.parse(readFileSync(join(stateDir, 'megai-router-health.json'), 'utf8'));
  assert.deepEqual(Object.keys(saved), ['openai-codex'], 'only the provider and its until');
  const b = harness({ stateDir }); // a new Pi session
  await b.prompt("payment webhook qo'sh");
  assert.equal(b.st.model.provider, 'opencode-go', 'no first request to the exhausted provider');
  const c = harness(); // a session with its own state dir: unaffected
  await c.prompt("payment webhook qo'sh");
  assert.equal(c.st.model.provider, 'openai-codex');
});

test('the config comes from MEGAI_ROUTER_CONFIG (all tiers on GPT)', async () => {
  const gpt = { model: 'openai-codex/gpt-6.2-sol', thinking: 'high' };
  const h = harness({ config: configFile({ ...DEFAULT_CONFIG, tiers: { fast: gpt, deep: gpt, critical: { ...gpt, thinking: 'xhigh' } } }) });
  await h.prompt('auth qanday ishlaydi?');
  assert.equal(at(h.st), 'openai-codex/gpt-6.2-sol:high', 'the fast tier is GPT here');
});
