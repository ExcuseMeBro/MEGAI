import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath, pathToFileURL } from 'node:url';

// megai#1818: acp_delegate children (lanes) do their own work without nested delegates or sleep polling.
const EXT = fileURLToPath(new URL('../pi-config/agent/extensions/megai-delegate-lane/index.ts', import.meta.url));
let seq = 0;

async function load(env) {
  const keys = ['PI_ACP_DELEGATE_DEPTH', 'MEGAI_DELEGATE_LANE'];
  const saved = Object.fromEntries(keys.map((k) => [k, process.env[k]]));
  for (const k of keys) if (env[k] === undefined) delete process.env[k]; else process.env[k] = env[k];
  try {
    const mod = await import(`${pathToFileURL(EXT).href}?n=${++seq}`);
    const h = {};
    mod.default({ on: (e, f) => (h[e] = f) });
    return { h, mod };
  } finally {
    for (const k of keys) if (saved[k] === undefined) delete process.env[k]; else process.env[k] = saved[k];
  }
}
const bash = (command) => ({ toolName: 'bash', input: { command } });

test('only a delegated child (depth >= 1) or MEGAI_DELEGATE_LANE=1 is a lane', async () => {
  for (const [env, lane] of [[{}, false], [{ PI_ACP_DELEGATE_DEPTH: '0' }, false], [{ PI_ACP_DELEGATE_DEPTH: '1' }, true],
    [{ PI_ACP_DELEGATE_DEPTH: '2' }, true], [{ PI_ACP_DELEGATE_DEPTH: '1', MEGAI_DELEGATE_LANE: '0' }, false], [{ MEGAI_DELEGATE_LANE: '1' }, true]]) {
    const s = await load(env);
    assert.equal(Boolean(s.h.before_agent_start), lane, JSON.stringify(env));
    assert.equal(Boolean(s.h.tool_call), lane, JSON.stringify(env));
  }
});

test('lane prompt: section added in place, appended when the prompt is forced', async () => {
  const s = await load({ PI_ACP_DELEGATE_DEPTH: '1' });
  const ev = { systemPromptOptions: { sections: {} }, systemPrompt: 'base' };
  assert.equal(await s.h.before_agent_start(ev), undefined, 'never returns systemPrompt unforced');
  assert.match(ev.systemPromptOptions.sections.delegate_lane, /slowest lane[\s\S]*only the failing tests[\s\S]*full required suite ONCE/);
  const forced = { systemPromptOptions: { forceSystemPrompt: 'x' }, systemPrompt: 'base' };
  assert.match((await s.h.before_agent_start(forced)).systemPrompt, /^base\n\n<delegate_lane>\n[\s\S]*<\/delegate_lane>$/);
});

test('lane blocks nested acp_delegate and acp_delegate_wait, not other tools', async () => {
  const s = await load({ PI_ACP_DELEGATE_DEPTH: '1' });
  for (const toolName of ['acp_delegate', 'acp_delegate_wait']) {
    const r = await s.h.tool_call({ toolName, input: { agent: 'reviewer', task: 'review' } });
    assert.equal(r?.block, true, toolName);
    assert.match(r.reason, /do this work yourself/);
  }
  for (const toolName of ['read', 'edit', 'acp_delegate_cancel']) assert.equal(await s.h.tool_call({ toolName, input: {} }), undefined, toolName);
});

test('lane blocks sleep polling, lets short sleeps and normal commands through', async () => {
  const s = await load({ PI_ACP_DELEGATE_DEPTH: '1' });
  const blocked = [
    'sleep 30',
    'sleep 1m',
    'sleep 20 && sleep 15',
    'cd /x; sleep 760; worker logs job',
    'until worker status | grep -q done; do sleep 10; done',
    'while true; do worker logs j | tail -3; sleep 5; done',
    'for i in $(seq 60); do curl -sf localhost:8080 && break; sleep 5; done',
    'timeout 600 bash -c "while ! test -f out; do sleep 15; done"',
  ];
  for (const c of blocked) {
    const r = await s.h.tool_call(bash(c));
    assert.equal(r?.block, true, c);
    assert.match(r.reason, /Sleep polling blocked/);
  }
  const allowed = [
    'sleep 2; curl -s localhost:3000',
    'until curl -sf localhost:3000; do sleep 1; done',
    'for f in *.ts; do echo $f; done; sleep 3',
    'while read l; do echo "$l"; done < f; sleep 4',
    'npm test -- --grep "sleep 99"x',
    'worker run --once --ref abc -- npm test',
    'echo nosleep 50',
  ];
  for (const c of allowed) assert.equal(await s.h.tool_call(bash(c)), undefined, c);
});

test('sleepPoll: units add up and the threshold is inclusive', async () => {
  const { mod } = await load({});
  assert.equal(mod.sleepPoll('sleep 29'), null);
  assert.equal(mod.sleepPoll('sleep 29.9'), null);
  assert.equal(mod.sleepPoll('sleep 0.5m'), 'sleep 30 s');
  assert.equal(mod.sleepPoll('sleep 1m 30'), 'sleep 90 s');
  assert.equal(mod.sleepPoll(undefined), null);
});
