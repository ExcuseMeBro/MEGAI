import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, readFileSync, readdirSync, realpathSync, rmSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath, pathToFileURL } from 'node:url';
import {
  CUSTOM_TYPE, NUDGE, buildNudge, classifyFinal, isReservedBlock, maxFromEnv, isGptModel,
} from '../pi-defaults/extensions/megai-keep-going/keep-going-core.mjs';
import { decide, decideWithJudge } from '../pi-defaults/extensions/megai-keep-going/index.ts';
import { buildJudgeInput, parseVerdict, pickJudge } from '../pi-defaults/extensions/megai-keep-going/judge.mjs';
import { piPackageRoot } from './pi-package.mjs';

const extensionPath = fileURLToPath(new URL('../pi-defaults/extensions/megai-keep-going/index.ts', import.meta.url));

test('classifier: premature stops by kind', () => {
  const cases = [
    ['Implemented the parser. Shall I also wire the CLI?', {}, 'ask'],
    ['Rejani tayyorladim. Boshlaymi?', {}, 'ask'],
    ['Which approach would you prefer: A or B?', {}, 'ask'],
    ['I reviewed the module. I will now implement the retry logic.', { edited: true, toolsRan: true }, 'announce'],
    ["Got it. Next, I'll run the tests and fix failures.", { toolsRan: true }, 'announce'],
    ['Kodni o‘qib chiqdim. Endi migratsiyani yozaman.', { toolsRan: true }, 'announce'],
    ['Hammasi aniq. Migratsiyani yozishni boshlayman.', { toolsRan: true }, 'announce'],
    ['Понял задачу. Сейчас исправлю обработчик.', { toolsRan: true }, 'announce'],
    ['Implementing the full sync engine is too large for a single turn.', { toolsRan: true }, 'refusal'],
    ['I can\'t complete the payment integration here.', {}, 'refusal'],
    ['Added the model.\n\nRemaining work:\n- endpoints\n- tests', { edited: true, toolsRan: true }, 'unfinished'],
    ['Model qo‘shildi. Qolgan ishlar: endpoint va testlar.', { edited: true, toolsRan: true }, 'unfinished'],
    ['The endpoint is not yet implemented.', { edited: true, toolsRan: true }, 'unfinished'],
    ['Plan:\n1. Add table\n2. Add API\n3. Add UI', { toolsRan: false }, 'plan'],
    ['No code changes were made.', { toolsRan: true }, 'not-done'],
    ['Investigated.\n\nNext steps:\n- patch the handler', { toolsRan: true }, 'unfinished'],
  ];
  for (const [text, opts, expected] of cases) assert.equal(classifyFinal(text, opts), expected, text);
});

test('classifier: finished reports and real blockers are left alone', () => {
  const quiet = [
    ['Delivered 1a2b3c4 to origin/dev; tests pass; Brokan megai#1 → review.', { edited: true, toolsRan: true }],
    ['Done. If you want, I can also add a dark theme later.', { edited: true, toolsRan: true }],
    ['Plan:\n1. a\n2. b\n3. c', { toolsRan: true }],
    ['Fixed the bug and added a regression test. Run `/reload` to pick it up.', { edited: true, toolsRan: true }],
    ['Everything else is delivered. I need the Stripe API key to finish the live check; shall I wait?', { edited: true, toolsRan: true }],
    ['Merged to dev. Pushing to main needs your approval: proceed?', { edited: true, toolsRan: true }],
    ['The staging host is unreachable, so the deploy smoke check is blocked.', { toolsRan: true }],
    ['Task paused: missing migration owner.\nFACTORY_PAUSE', { toolsRan: true }],
    ['I mentioned earlier that I will now implement it, and it is implemented and tested.', { edited: true, toolsRan: true }],
    ['1. Add table\n2. Add API\n3. Add UI', { toolsRan: false }],
    ['Lane 2 delivered. #1065 agenti hali ishlamoqda; natijasi kelgach birlashtiriladi.', { edited: true, toolsRan: true }],
    ['Kod tayyor. Xotira bosimi og‘ir DB testlarini bloklayapti; gate Brokan’da qayd etildi.', { edited: true, toolsRan: true }],
    ['Qolgan ishlar provayder ruxsati va production tasdig‘ini kutyapti.', { edited: true, toolsRan: true }],
    ['', {}],
  ];
  for (const [text, opts] of quiet) assert.equal(classifyFinal(text, opts), null, text);
  assert.ok(isReservedBlock('Need the production database password to continue.'));
  assert.equal(isReservedBlock('Delivered to dev.'), false);
  // megai#1686: a busy heavy-test slot is waited for in the turn; only a slot still busy after the wait is a gate.
  assert.equal(isReservedBlock("Tests are queued: the heavy-test lock is held by another session, I'll deliver when it frees."), false);
  assert.equal(isReservedBlock("Testlar navbatda: umumiy heavy-test lock'ini boshqa sessiya ushlab turibdi."), false);
  assert.ok(isReservedBlock('The heavy-test slot was still busy after a 60 minute wait; the gate is recorded in Brokan.'));
  assert.ok(isReservedBlock('The heavy-test lock was still held by another session after a 60 minute wait; the gate is recorded in Brokan.'));
  assert.ok(isReservedBlock("Heavy-test lock 60 daqiqa kutgandan keyin ham band; gate Brokan'da qayd etildi."));
  assert.ok(isReservedBlock('The heavy-test lock was still busy for 60 minutes; the gate is recorded in Brokan.'));
  assert.equal(classifyFinal('The heavy-test lock was still busy for 60 minutes; shall I retry?', {}), null);
  assert.ok(isReservedBlock("Heavy-test lock 60 daqiqa davomida band bo'ldi; gate Brokan'da qayd etildi."));
  assert.equal(classifyFinal('The upload endpoint was busy after 2 minutes, so I retried it. Shall I proceed?', {}), 'ask');
});

test('nudge text escalates and keeps the reserved boundary', () => {
  assert.match(NUDGE, /pre-approved/);
  const first = buildNudge('announce', 1, 3), second = buildNudge('announce', 2, 3);
  assert.match(first, /^\[megai keep-going 1\/3 · announce\]/);
  assert.doesNotMatch(first, /repeated stop/);
  assert.match(second, /repeated stop/);
  for (const text of [first, second]) assert.match(text, /production data, real money movement, main\/release\/tag\/force push, spending/);
  assert.equal(maxFromEnv({}), 3);
  assert.equal(maxFromEnv({ MEGAI_KEEP_GOING_MAX: '5' }), 5);
  assert.equal(maxFromEnv({ MEGAI_KEEP_GOING_MAX: '99' }), 8);
  assert.equal(maxFromEnv({ MEGAI_KEEP_GOING_MAX: 'x' }), 3);
  assert.ok(isGptModel({ provider: 'openai', id: 'gpt-6.1-sol' }));
  assert.equal(isGptModel({ provider: 'anthropic', id: 'claude-opus' }), false);
});

const user = (text) => ({ role: 'user', content: text });
const said = (text) => ({ role: 'assistant', content: [{ type: 'text', text }] });
const tool = (name = 'bash') => ({ role: 'assistant', content: [{ type: 'toolCall', id: 't', name, arguments: {} }] });
const own = () => ({ role: 'custom', customType: CUSTOM_TYPE, content: 'nudge', display: true });
const settle = (messages, extra = {}) => ({ outcome: 'completed', continue: false, entries: [],
  context: { contextMessages: messages, llmMessages: [], pendingMessages: [], canContinue: false }, ...extra });
const gpt = { provider: 'openai', id: 'gpt-6.1-sol' };

test('decide: model scope, outcome, pending input and question prompts', () => {
  const stop = [user('Add retries'), tool(), said('I will now add the retry logic.')];
  assert.deepEqual(decide(settle(stop), gpt, {}), { reason: 'announce', round: 1, max: 3 });
  assert.equal(decide(settle(stop), { provider: 'anthropic', id: 'claude' }, {}), null);
  assert.ok(decide(settle(stop), { provider: 'anthropic', id: 'claude' }, { MEGAI_KEEP_GOING: 'all' }));
  assert.equal(decide(settle(stop), gpt, { MEGAI_KEEP_GOING: '0' }), null);
  assert.equal(decide(settle(stop, { outcome: 'aborted' }), gpt, {}), null);
  assert.equal(decide(settle(stop, { continue: true }), gpt, {}), null);
  const pending = settle(stop); pending.context.pendingMessages = [user('wait')];
  assert.equal(decide(pending, gpt, {}), null);
  assert.equal(decide(settle([user('Is this safe?'), said('Shall I patch it?')]), gpt, {}), null);
});

test('decide: bounded budget, repeat and no-progress stops, Factory segments', () => {
  const env = {};
  const base = [user('Build the export'), tool('edit')];
  assert.equal(decide(settle([...base, said('Shall I proceed?'), own(), tool(), said('Next, I will run the tests.')]), gpt, env).round, 2);
  // Same reply after a nudge: the model is not moving.
  assert.equal(decide(settle([...base, said('Shall I proceed?'), own(), said('Shall I proceed?')]), gpt, env), null);
  // Two text-only answers in a row after nudges.
  assert.equal(decide(settle([...base, said('Shall I proceed?'), own(), said('Should I start now?'), own(), said('Can I begin?')]), gpt, env), null);
  // Progress between nudges keeps the budget alive up to the limit.
  const progressing = [...base, said('Shall I proceed?'), own(), tool(), said('Should I start step 2?'), own(), tool(), said('Can I do step 3?')];
  assert.equal(decide(settle(progressing), gpt, env).round, 3);
  assert.equal(decide(settle([...progressing, own(), tool(), said('May I do step 4?')]), gpt, env), null);
  assert.equal(decide(settle([...progressing, own(), tool(), said('May I do step 4?')]), gpt, { MEGAI_KEEP_GOING_MAX: '5' }).round, 4);
  // A Factory task message starts a fresh budget.
  const factory = { role: 'custom', customType: 'megai-factory', content: 'Run megai#2', display: true };
  assert.equal(decide(settle([...progressing, own(), tool(), said('Delivered.'), factory, tool(), said('Shall I continue?')]), gpt, env).round, 1);
  // Other custom messages (memory recall) do not reset it.
  const recall = { role: 'custom', customType: 'agentmemory', content: 'recall', display: false };
  assert.equal(decide(settle([...progressing, own(), recall, tool(), said('May I do step 4?')]), gpt, env), null);
});

// The installed Pi SDK with its native faux model drives the real extension through
// agent_before_settle, so the continuation is a real provider request.
const root = piPackageRoot();
const native = { timeout: 60000 };

async function session(t, respond, judge = () => '{"verdict":"done","missing":""}', judgeOn = true) {
  const { createAgentSession, DefaultResourceLoader, ModelRuntime, SessionManager, SettingsManager } =
    await import(pathToFileURL(join(root, 'dist/index.js')));
  const { fauxProvider, fauxAssistantMessage, InMemoryCredentialStore } =
    await import(pathToFileURL(join(dirname(root), 'pi-ai/dist/index.js')));
  const base = realpathSync(mkdtempSync(join(tmpdir(), 'pi-keep-going-')));
  const cwd = join(base, 'cwd'), agentDir = join(base, 'agent');
  mkdirSync(cwd); mkdirSync(agentDir);
  const priorDir = process.env.PI_CODING_AGENT_DIR, priorMode = process.env.MEGAI_KEEP_GOING, priorJudge = process.env.MEGAI_KEEP_GOING_JUDGE;
  process.env.PI_CODING_AGENT_DIR = agentDir;
  process.env.MEGAI_KEEP_GOING = 'all'; // The faux model is not a GPT model.
  const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false } }, { projectTrusted: true });
  const resourceLoader = new DefaultResourceLoader({ cwd, agentDir, settingsManager,
    additionalExtensionPaths: [extensionPath], noSkills: true, noContextFiles: true, noPromptTemplates: true, noThemes: true });
  await resourceLoader.reload();
  assert.deepEqual(resourceLoader.getExtensions().errors, []);
  const modelRuntime = await ModelRuntime.create({ credentials: new InMemoryCredentialStore(),
    modelsPath: null, modelsStorePath: join(base, 'models-cache.json'), refreshOnCreate: false });
  const faux = fauxProvider({ models: [{ id: 'fixture', reasoning: true }, { id: 'gpt-6-luna', reasoning: true }] });
  modelRuntime.registerNativeProvider(faux.provider);
  if (judgeOn) process.env.MEGAI_KEEP_GOING_JUDGE = `${faux.getModel().provider}/gpt-6-luna`; else delete process.env.MEGAI_KEEP_GOING_JUDGE;
  const { session: s } = await createAgentSession({ cwd, agentDir, resourceLoader, settingsManager, modelRuntime,
    model: faux.getModel(), thinkingLevel: 'low', sessionManager: SessionManager.inMemory(cwd), noTools: 'all' });
  await s.bindExtensions({ mode: 'rpc', uiContext: { notify: () => {}, setStatus: () => {} },
    abortHandler: () => { void s.abort(); }, onError: (error) => { throw error; } });
  const calls = [], judged = [];
  faux.setResponses(Array.from({ length: 24 }, () => async (context, _options, _state, model) => {
    const last = context.messages.at(-1);
    const text = typeof last?.content === 'string' ? last.content : last?.content?.map((b) => b.text ?? '').join('\n');
    if (model.id === 'gpt-6-luna') { judged.push(text); return fauxAssistantMessage(judge(judged.length, text)); }
    calls.push(text);
    return fauxAssistantMessage(respond(calls.length, text));
  }));
  t.after(() => {
    s.dispose();
    if (priorDir === undefined) delete process.env.PI_CODING_AGENT_DIR; else process.env.PI_CODING_AGENT_DIR = priorDir;
    if (priorMode === undefined) delete process.env.MEGAI_KEEP_GOING; else process.env.MEGAI_KEEP_GOING = priorMode;
    if (priorJudge === undefined) delete process.env.MEGAI_KEEP_GOING_JUDGE; else process.env.MEGAI_KEEP_GOING_JUDGE = priorJudge;
    rmSync(base, { recursive: true, force: true });
  });
  return { s, calls, judged };
}

test('native Pi: an announce-and-stop reply gets a real continuation', native, async (t) => {
  const { s, calls } = await session(t, (n) => (n === 1 ? 'I read the code. I will now implement the exporter.' : 'Implemented the exporter and its tests; all pass.'));
  await s.prompt('Add a CSV exporter');
  assert.equal(calls.length, 2);
  assert.match(calls[1], /\[megai keep-going 1\/3 · announce\]/);
  const custom = s.messages.filter((m) => m.role === 'custom' && m.customType === CUSTOM_TYPE);
  assert.equal(custom.length, 1);
});

test('native Pi: a model that keeps asking stops after the no-progress guard', native, async (t) => {
  const { s, calls } = await session(t, (n) => `Step ${n} looks ready. Shall I proceed with step ${n}?`);
  await s.prompt('Migrate the settings page');
  assert.equal(calls.length, 3); // prompt + two nudges, then two text-only answers in a row stop it
  assert.match(calls[2], /keep-going 2\/3 · ask\].*repeated stop/);
});

test('native Pi: a finished report and a question prompt get no nudge', native, async (t) => {
  const { s, calls } = await session(t, (n) => (n === 1 ? 'Delivered abc1234 to origin/dev; tests pass.' : 'Shall I explain more?'));
  await s.prompt('Fix the typo in the footer');
  await s.prompt('Why did the build fail?');
  assert.equal(calls.length, 2);
});

// The judge is off unless the user names its model (megai#2591): it costs an extra call per run.
const JUDGE_ON = { MEGAI_KEEP_GOING_JUDGE: 'openai/gpt-6-luna' };

test('judge: input is bounded, verdicts parse strictly, only an explicit model is used', () => {
  const input = buildJudgeInput({ request: 'Add export', reply: 'x'.repeat(9000), edited: true,
    calls: Array.from({ length: 50 }, (_, i) => ({ name: 'bash', arguments: { command: `step ${i} ` + 'y'.repeat(500) } })) });
  assert.ok(input.length < 16000);
  assert.match(input, /first 10 omitted/);
  assert.match(input, /files edited: yes/);
  assert.deepEqual(parseVerdict('ok {"verdict":"continue","missing":"tests not run"}'), { verdict: 'continue', missing: 'tests not run' });
  assert.equal(parseVerdict('{"verdict":"maybe"}'), null);
  assert.equal(parseVerdict('not json'), null);
  const models = { 'openai/gpt-6-luna': { provider: 'openai', id: 'gpt-6-luna' }, 'opencode-go/claude-haiku-5-5': { provider: 'opencode-go', id: 'claude-haiku-5-5' } };
  const registry = { find: (p, id) => models[`${p}/${id}`], hasConfiguredAuth: () => true };
  assert.equal(pickJudge(registry, { provider: 'openai', id: 'gpt-6.1-sol' }, {}), undefined, 'off by default');
  assert.equal(pickJudge(registry, { provider: 'openai', id: 'gpt-6.1-sol' }, JUDGE_ON).id, 'gpt-6-luna');
  for (const bad of ['gpt-6-luna', '/gpt-6-luna', 'openai/', 'openai/unknown']) assert.equal(pickJudge(registry, { provider: 'openai', id: 'x' }, { MEGAI_KEEP_GOING_JUDGE: bad }), undefined, bad);
  assert.equal(pickJudge(registry, { provider: 'openai', id: 'x' }, { MEGAI_KEEP_GOING_JUDGE: 'off' }), undefined);
  assert.equal(pickJudge(registry, { provider: 'openai', id: 'x' }, { MEGAI_KEEP_GOING_JUDGE: 'opencode-go/claude-haiku-5-5' }).provider, 'opencode-go');
  const noAuth = { ...registry, hasConfiguredAuth: () => false };
  assert.equal(pickJudge(noAuth, { provider: 'openai', id: 'x' }, JUDGE_ON).id, 'gpt-6-luna', 'session provider is already authenticated');
  assert.equal(pickJudge(noAuth, { provider: 'openai', id: 'x' }, { MEGAI_KEEP_GOING_JUDGE: 'opencode-go/claude-haiku-5-5' }), undefined);
});

test('judge: files written through shell tools are not reported as "no edits" (megai#1684)', async () => {
  const fizz = { name: 'ipython', arguments: { code: "open('fizzbuzz.py','w').write(src)" } };
  const plain = buildJudgeInput({ request: 'Create fizzbuzz.py', reply: 'DONE', calls: [fizz], edited: false, shell: true });
  assert.doesNotMatch(plain, /files edited: no/);
  assert.match(plain, /files edited: unknown/);
  assert.match(buildJudgeInput({ request: 'r', reply: 'DONE', calls: [], edited: false }), /files edited: no\)/);
  let input = '';
  const registry = { find: () => ({ provider: 'openai', id: 'gpt-6-luna' }), hasConfiguredAuth: () => true,
    streamSimple: (_m, req) => { input = req.messages[0].content[0].text; return { result: async () => ({ stopReason: 'stop', content: [{ type: 'text', text: '{"verdict":"done","missing":""}' }] }) }; } };
  const ctx = { model: gpt, modelRegistry: registry };
  const judged = async (name, args) => {
    input = null;
    await decideWithJudge(settle([user('Create fizzbuzz.py'), { ...tool(name), content: [{ type: 'toolCall', id: 'c1', name, arguments: args }] }, said('DONE')]), ctx, JUDGE_ON);
    assert.notEqual(input, null, `judge not asked for ${JSON.stringify(args)}`);
    return input;
  };
  const writes = [
    ['ipython', { code: "with open('fizzbuzz.py', 'w') as f:\n    f.write(src)" }],
    ['ipython', { code: 'open("fizzbuzz.py", mode="w").write(src)' }],
    ['ipython', { code: "Path('fizzbuzz.py').write_text(src)" }],
    ['bash', { command: "cat > fizzbuzz.py <<'EOF'\nprint(1)\nEOF" }],
    ['bash', { command: 'printf x > out.txt' }],
    ['bash', { command: 'echo all: > Makefile' }],
    ['bash', { command: 'cd src && mv a.py b.py' }],
    ['ipython', { code: '%%writefile fizzbuzz.py\nprint(1)' }],
    ['ipython', { code: "df.to_csv('out.csv')" }],
    ['ipython', { code: 'json.dump(obj, f)' }],
    ['ipython', { code: "r = await bash('printf x > out.txt')" }],
    ['ipython', { code: "import os\nos.remove('old.txt')" }],
    ['ipython', { code: '!echo hi > f.txt' }],
    ['ipython', { code: '%%bash\necho hi > f.txt' }],
    ['bash', { command: `python3 -c "open('x','w').write('1')"` }],
    ['bash', { command: "sed -i 's/a/b/' f.txt" }],
    ['ipython', { code: "open(os.path.join(out, 'fizzbuzz.py'), 'w').write(src)" }],
    ['ipython', { code: "with Path('fizzbuzz.py').open('w') as f:\n    f.write(src)" }],
    ['ipython', { code: "subprocess.run('cat > f', shell=True)" }],
  ];
  for (const [name, args] of writes) assert.match(await judged(name, args), /files edited: unknown/, JSON.stringify(args));
  const reads = [
    ['bash', { command: 'npm test' }],
    ['bash', { command: 'git status && ls -la' }],
    ['ipython', { code: "print(open('fizzbuzz.py').read())" }],
    ['bash', { command: 'grep -rn "os.remove" src' }],
    ['bash', { command: 'grep -rn "mkdir " scripts; ls 2>/dev/null' }],
    ['bash', { command: 'make test 2>&1 | tail -5' }],
    ['bash', { command: 'grep -rn "cat >" docs' }],
    ['bash', { command: 'grep -rn "sed -i" scripts' }],
    ['bash', { command: "grep -rn 'a > b' src && grep -rn apply_patch . >/dev/null" }],
    ['bash', { command: 'python3 -c "print(1)"' }],
    ['ipython', { code: 'if len(rows) > limit:\n    print(rows)' }],
    ['ipython', { code: "r = await bash('grep -rn \"tee \" src 2>/dev/null')" }],
    ['read', { path: 'fizzbuzz.py' }],
  ];
  for (const [name, args] of reads) assert.match(await judged(name, args), /files edited: no\)/, JSON.stringify(args));
});

test('keep-going: pi-config snapshot and pi-defaults copies are identical (megai#1684)', () => {
  const root = fileURLToPath(new URL('..', import.meta.url));
  const a = join(root, 'pi-defaults/extensions/megai-keep-going'), b = join(root, 'pi-config/agent/extensions/megai-keep-going');
  const names = readdirSync(a).sort();
  assert.deepEqual(readdirSync(b).sort(), names);
  for (const n of names) assert.equal(readFileSync(join(b, n), 'utf8'), readFileSync(join(a, n), 'utf8'), n);
});

// Pi reaches billion-context in process, or through the one loopback daemon all agents share.
test('billion-context snapshot never makes a nested pi start its own proxy (megai#1684, megai#2591)', () => {
  const cfg = JSON.parse(readFileSync(fileURLToPath(new URL('../pi-config/extras/config/billion-context/billion-context.json', import.meta.url)), 'utf8'));
  assert.ok(cfg.pi?.inline === true || /^http:\/\/(?:127\.0\.0\.1|localhost):\d+\/?$/.test(cfg.native?.attachUrl ?? ''), JSON.stringify(cfg.native));
});

test('judge: skipped for regex hits, reserved blockers, Factory markers and question prompts', async () => {
  let asked = 0;
  const registry = { find: () => ({ provider: 'openai', id: 'gpt-6-luna' }), hasConfiguredAuth: () => true,
    streamSimple: () => { asked++; return { result: async () => ({ stopReason: 'stop', content: [{ type: 'text', text: '{"verdict":"continue","missing":"wire the CLI"}' }] }) }; } };
  const ctx = { model: gpt, modelRegistry: registry };
  const run = (final, prompt = 'Build the export', env = JUDGE_ON) => decideWithJudge(settle([user(prompt), tool('edit'), said(final)]), ctx, env);
  assert.equal((await run('I will now run the tests.')).reason, 'announce');
  assert.equal(asked, 0);
  assert.equal(await run('Need the Stripe API key from you to finish.'), null);
  assert.equal(await run('Paused.\nFACTORY_PAUSE'), null);
  assert.equal(await run('It is fine.', 'Is this fine?'), null);
  assert.equal(asked, 0);
  assert.equal(await run('Exporter added.', undefined, {}), null);
  assert.equal(asked, 0, 'no model call without an explicit judge');
  assert.deepEqual(await run('Exporter added.'), { reason: 'judge', round: 1, max: 3, missing: 'wire the CLI' });
  assert.equal(asked, 1);
  const failing = { ...ctx, modelRegistry: { ...registry, streamSimple: () => ({ result: async () => { throw new Error('offline'); } }) } };
  assert.equal(await decideWithJudge(settle([user('Build it'), tool('edit'), said('Exporter added.')]), failing, JUDGE_ON), null);
});

test('native Pi: the judge continues an unfinished run and names the missing item', native, async (t) => {
  const { s, calls, judged } = await session(t,
    (n) => (n === 1 ? 'Added the exporter module.' : 'Wired the CLI flag and ran the tests; all pass.'),
    (n) => (n === 1 ? '{"verdict":"continue","missing":"the --csv CLI flag is not wired"}' : '{"verdict":"done","missing":""}'));
  await s.prompt('Add a CSV exporter with a --csv flag');
  assert.equal(calls.length, 2);
  assert.equal(judged.length, 2);
  assert.match(judged[0], /## User request\n\nAdd a CSV exporter/);
  assert.match(calls[1], /keep-going 1\/3 · judge\].*Still missing: the --csv CLI flag is not wired/);
});

test('native Pi: judge failure or "done" never continues', native, async (t) => {
  const { s, calls, judged } = await session(t, () => 'Done; tests pass.', () => 'garbage');
  await s.prompt('Fix the footer');
  assert.equal(calls.length, 1);
  assert.equal(judged.length, 1);
});

test('native Pi: without an explicit judge a finished run makes no extra model call', native, async (t) => {
  const { s, calls, judged } = await session(t, () => 'Added the exporter module.', undefined, false);
  await s.prompt('Add a CSV exporter');
  assert.equal(calls.length, 1);
  assert.equal(judged.length, 0);
});
