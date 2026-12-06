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

test('sleepPoll: real lane commands (2026-12-06/07) — bounded deploy polls and heartbeats pass, long polls are blocked', async () => {
  const { mod } = await load({});
  // del_mxc8qnw5_5n9c: up to 50 × 20 s on a job log; the lane spent 760 s here.
  assert.match(mod.sleepPoll('for i in $(seq 1 50); do grep -q "^EXIT" /tmp/g.log && break; sleep 20; done; tail -15 /tmp/g.log'), /50 rounds × 20 s/);
  // del_mxc8qnw5_owgj: 7 × 15 s waiting for an external deployer, no blocking alternative.
  assert.equal(mod.sleepPoll(`ssh host 'bash -s' <<'SH'\nfor i in $(seq 1 7); do\n  row=$(grep -F "$sha" "$log" | grep -F 'stage' | tail -1)\n  case "$row" in *'"event": "deployed"'*) break;; esac\n  test "$i" = 7 || sleep 15\ndone\nSH`), null);
  assert.equal(mod.sleepPoll("for i in $(seq 1 10); do docker logs c | grep -q moved && break; test $i = 10 || sleep 8; done"), null);
  // del_mxc8dtmd_slsz: a heartbeat inside the worker job keeps the idle watchdog quiet.
  assert.equal(mod.sleepPoll("( while :; do sleep 90 & timer=$!; wait $timer; printf beat; done ) & hb=$!"), null);
  assert.match(mod.sleepPoll('for ((i=0; i<40; i++)); do sleep 5; done'), /40 rounds/);
  assert.match(mod.sleepPoll('for i in {1..30}; do sleep 5; done'), /30 rounds/);
  assert.equal(mod.sleepPoll('for h in a b c; do curl -sf $h || sleep 5; done'), null);
  assert.match(mod.sleepPoll('for f in *.log; do sleep 30; done'), /sleeps 30 s per round/);
});

test('sleepPoll: units add up and the threshold is inclusive', async () => {
  const { mod } = await load({});
  assert.equal(mod.sleepPoll('sleep 29'), null);
  assert.equal(mod.sleepPoll('sleep 29.9'), null);
  assert.equal(mod.sleepPoll('sleep 0.5m'), 'sleep 30 s');
  assert.equal(mod.sleepPoll('sleep 1m 30'), 'sleep 90 s');
  assert.equal(mod.sleepPoll(undefined), null);
});

test('lane: the 4th run of the same full suite is blocked; filtered and --once runs are not counted', async () => {
  const s = await load({ PI_ACP_DELEGATE_DEPTH: '1' });
  const full = 'cd /w && worker run --image n -- npx playwright test --project=chromium > /tmp/e2e-1.log 2>&1';
  for (let i = 0; i < 3; i++) assert.equal(await s.h.tool_call(bash(full.replace('e2e-1', `e2e-${i}`))), undefined, `run ${i + 1}`);
  const r = await s.h.tool_call(bash('worker run --detach --image n -- npx  playwright test --project=chromium | tail -5'));
  assert.equal(r?.block, true);
  assert.match(r.reason, /Full-suite rerun blocked[\s\S]*npx playwright test --project=chromium[\s\S]*--grep/);
  for (const c of ['npx playwright test e2e/login.spec.ts', 'npx playwright test --grep "login"', 'npx playwright test --last-failed',
    'worker run --once --ref abc --image n -- npx playwright test --project=chromium', 'worker wait job-1'])
    assert.equal(await s.h.tool_call(bash(c)), undefined, c);
  assert.equal(await s.h.tool_call(bash('npx playwright test --project=firefox')), undefined, 'another suite has its own count');
  await s.h.session_start({});
  assert.equal(await s.h.tool_call(bash(full)), undefined, 'a new session starts counting again');
});

test('suiteRuns: full runs vs focused runs across runners', async () => {
  const { mod } = await load({});
  for (const c of ['npm run test:e2e', 'pnpm e2e', 'npx playwright test --project=x'])
    assert.equal(mod.suiteRuns(c).length, 1, c);
  for (const c of ['npm test', 'npm run test:e2e', 'pnpm e2e', 'pytest -q', 'pytest -x tests/', 'python -m pytest', 'go test ./...', 'go test -count=1 ./...',
    'vitest run', 'cargo test', './gradlew connectedAndroidTest', 'make test', 'bun test'])
    assert.equal(mod.suiteRuns(`worker run --image x -- ${c}`).length, 1, c);
  for (const c of ['pytest tests/test_api.py', 'pytest -k login', 'pytest a.py::test_x', 'go test -run TestX ./...', 'go test ./internal/auth', 'vitest run src/a.test.ts',
    'jest -t "renders"', 'npm test -- --grep x', 'echo npm testing', 'git log --grep test', 'worker logs job', 'cat pytest.ini'])
    assert.deepEqual(mod.suiteRuns(`worker run --image x -- ${c}`), [], c);
  for (const c of ['npm test', 'pytest -q', 'go test ./...', 'bash e2e/run-safety.test.sh']) assert.deepEqual(mod.suiteRuns(c), [], `cheap local ${c} is not counted`);
  // del_mxc8qnw5_n76t: the same E2E script launched from two directories is one suite; a -g run is focused.
  assert.deepEqual(mod.suiteRuns("worker run --detach --build super-admin/e2e/Dockerfile --root -- bash super-admin/e2e/worker.sh"), ['bash e2e/worker.sh']);
  assert.deepEqual(mod.suiteRuns("cd super-admin && bash e2e/worker.sh > /tmp/x.log"), ['bash e2e/worker.sh']);
  assert.deepEqual(mod.suiteRuns(`worker run --build d -- bash -c 'cd super-admin && npm ci && bash e2e/worker.sh -g "keyboard export"'`), []);
  assert.deepEqual(mod.suiteRuns("worker run --detach --ref $full --image node -- sh -ec 'npm ci && npm run check && npm test && npm run build'"), ['npm test']);
  assert.deepEqual(mod.suiteRuns('npx playwright test'), ['npx playwright test'], 'E2E counts even without worker');
});

test('lane: the 4th worker logs/status poll of one job is blocked; worker logs -f and other jobs are not', async () => {
  const s = await load({ PI_ACP_DELEGATE_DEPTH: '1' });
  for (let i = 0; i < 3; i++) assert.equal(await s.h.tool_call(bash('worker logs job-a | tail -20')), undefined);
  const r = await s.h.tool_call(bash('worker logs job-a | tail -40'));
  assert.equal(r?.block, true);
  assert.match(r.reason, /worker wait <JOB>/);
  for (const c of ['worker logs job-b', 'worker logs job-a -f', 'worker wait job-a']) assert.equal(await s.h.tool_call(bash(c)), undefined, c);
  for (let i = 0; i < 3; i++) await s.h.tool_call(bash('worker status'));
  assert.equal((await s.h.tool_call(bash('worker status')))?.block, true);
});
