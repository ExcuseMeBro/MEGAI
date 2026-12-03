// node --test router-core.test.mjs
// Expected tiers are the routing table in README.md, written by hand per prompt.
import assert from 'node:assert/strict';
import test from 'node:test';
import { DEFAULT_CONFIG, streamErrorStatus, classify, createHealth, currentTier, decide, fallbackFor, validateConfig } from './router-core.mjs';

const TABLE = [
  // [prompt, expected tier (null = keep current model)]
  ['ha', null],
  ['davom et', null],
  ['Ha, qil', null],
  ['ok', null],
  ["https://x.com/a/status/1 nima haqida aytilgan", 'fast'],
  ['auth qanday ishlaydi?', 'fast'],
  ['explain how the cache works', 'fast'],
  ['git status ko\'rsat', 'fast'],
  ['README dagi typo ni tuzat', 'fast'],
  ['testni tuzat', 'fast'],
  ['fix the failing date parser test', 'fast'],
  ['bu faylni qisqacha xulosa qil', 'fast'],
  ['/mdev', 'fast'],
  ['payment webhook qo\'sh', 'deep'],
  ['yangi ekran yarat profil uchun', 'deep'],
  ['login sahifasidagi xatoni tuzat', 'deep'],
  ['implement a new feature: CSV export for invoices', 'deep'],
  ['modellarni tasklarga qarab tanlaydigan qilish kerak bro ideal smart yechimlar kerak', 'deep'],
  ['buni qanday qilsak yaxshi, arxitektura qanday bo\'lsin', 'deep'],
  ['database schema migratsiyasini yoz', 'deep'],
  ['/grill checkout flow', 'deep'],
  ['/stretch scripts/sync.py: 10x faster', 'critical'],
  ['run a security audit of the api', 'critical'],
  ['/skill:security-audit', 'critical'],
  ['find all implicit invariants and prove them', 'critical'],
  ['salom', null],
];

test('routing table', () => {
  for (const [prompt, tier] of TABLE) {
    assert.equal(classify(prompt).tier, tier, prompt);
  }
});

test('fenced code and pasted blocks do not drive the tier', () => {
  const prompt = 'shu log nima degani?\n```\npayment auth migration failed: implement retry\n```';
  assert.equal(classify(prompt).tier, 'fast');
  assert.equal(classify('<pasted_content id=1>implement payment migration</pasted_content id=1> nima bu?').tier, 'fast');
});

test('long action spec goes deep', () => {
  assert.equal(classify(`update the parser so that ${'it handles one more case and '.repeat(60)}done`).tier, 'deep');
});

const GPT = { provider: 'openai-codex', id: 'gpt-6.2-sol', thinking: 'high' };
const DS = { provider: 'opencode-go', id: 'deepseek-v4.1-flash', thinking: 'high' };
const windows = { 'openai-codex/gpt-6.2-sol': 500_000, 'opencode-go/deepseek-v4.1-flash': 1_000_000 };
const windowOf = (p, i) => windows[`${p}/${i}`];

test('escalates from fast to deep and switches only thinking for critical', () => {
  const up = decide(classify('payment webhook qo\'sh'), { current: DS, windowOf });
  assert.deepEqual([up.target.provider, up.target.id, up.target.thinking], ['openai-codex', 'gpt-6.2-sol', 'high']);
  const crit = decide(classify('/stretch x'), { current: GPT, windowOf });
  assert.deepEqual([crit.target.id, crit.target.thinking], ['gpt-6.2-sol', 'xhigh']);
});

test('keeps the model for follow-ups, no signal and the same tier', () => {
  assert.equal(decide(classify('ha'), { current: GPT }).target, null);
  assert.equal(decide(classify('salom'), { current: GPT }).target, null);
  assert.equal(decide(classify('yangi ekran yarat'), { current: GPT, windowOf }).target, null);
});

test('moves down from deep only for clearly light prompts', () => {
  assert.equal(decide(classify('testni tuzat'), { current: GPT, windowOf }).target, null);
  const down = decide(classify('auth qanday ishlaydi?'), { current: GPT, windowOf });
  assert.equal(down.target.provider, 'opencode-go');
});

test('failing provider routes to the fallback tier', () => {
  let t = 0;
  const health = createHealth(DEFAULT_CONFIG, () => t);
  assert.equal(health.record('openai-codex', 429, 30), true);
  const d = decide(classify('payment webhook qo\'sh'), { current: DS, windowOf, healthy: p => health.healthy(p) });
  assert.equal(d.target, null, 'already on the fallback model');
  t = 31_000;
  assert.equal(health.healthy('openai-codex'), true, 'retry-after expires');
  health.record('opencode-go', 402);
  const d2 = decide(classify('auth qanday ishlaydi?'), { current: GPT, windowOf, healthy: p => health.healthy(p) });
  assert.equal(d2.target, null, 'fast provider failing: stay on deep');
});

test('5xx marks a provider unhealthy only after three in two minutes', () => {
  let t = 0;
  const health = createHealth(DEFAULT_CONFIG, () => t);
  assert.equal(health.record('openai-codex', 503), false);
  t = 10_000; assert.equal(health.record('openai-codex', 502), false);
  t = 20_000; assert.equal(health.record('openai-codex', 500), true);
  assert.equal(health.healthy('openai-codex'), false);
  t = 20_000 + 10 * 60_000 + 1;
  assert.equal(health.healthy('openai-codex'), true);
});

test('context larger than the target window picks the bigger window', () => {
  const d = decide(classify('payment webhook qo\'sh'), { current: DS, windowOf, contextTokens: 600_000 });
  assert.equal(d.target, null, 'deepseek (1M) already fits; GPT (500K) does not');
  const d2 = decide(classify('payment webhook qo\'sh'), { current: { provider: 'x', id: 'y' }, windowOf, contextTokens: 600_000 });
  assert.equal(d2.target.provider, 'opencode-go');
});

test('current tier', () => {
  assert.equal(currentTier(DEFAULT_CONFIG, GPT), 'deep');
  assert.equal(currentTier(DEFAULT_CONFIG, { ...GPT, thinking: 'xhigh' }), 'critical');
  assert.equal(currentTier(DEFAULT_CONFIG, DS), 'fast');
  assert.equal(currentTier(DEFAULT_CONFIG, { provider: 'deepseek', id: 'x' }), null);
});

test('a light keyword next to a substantive edit does not downgrade from deep', () => {
  const cls = classify('Update the README and rewrite the parser');
  assert.equal(cls.strong, false);
  assert.equal(decide(cls, { current: GPT, windowOf }).target, null);
});

test('context pressure overrides keeping, also for follow-ups, counting the incoming prompt', () => {
  const d = decide(classify('continue'), { current: GPT, windowOf, contextTokens: 450_000 });
  assert.equal(d.target.provider, 'opencode-go', '450K > 85% of 500K');
  const d2 = decide(classify('testni tuzat'), { current: GPT, windowOf, contextTokens: 400_000, incomingTokens: 30_000 });
  assert.equal(d2.target.provider, 'opencode-go', '430K with the prompt > 425K');
  assert.equal(decide(classify('continue'), { current: GPT, windowOf, contextTokens: 400_000 }).target, null);
});

test('an unfenced paste after the request does not pick the tier', () => {
  const prompt = `bu log nima degani?\n${'2026-12-03 INFO worker ok '.repeat(60)}production data migration failed`;
  assert.equal(classify(prompt).tier, 'fast');
});

test('fallbackFor picks a healthy, fitting tier from another provider', () => {
  const deep = { tier: 'deep', provider: 'openai-codex', id: 'gpt-6.2-sol', thinking: 'high' };
  assert.equal(fallbackFor(DEFAULT_CONFIG, deep, { windowOf }).provider, 'opencode-go');
  assert.equal(fallbackFor(DEFAULT_CONFIG, deep, { windowOf, healthy: p => p !== 'opencode-go' }), null);
});

test('invalid config entries fall back to the defaults', () => {
  const c = validateConfig({ tiers: { deep: { thinking: 'high' }, fast: { model: 'a/b', thinking: 'turbo' }, critical: { model: 'x/y', thinking: 'max' } },
    fallback: { deep: 'nope', fast: 'critical' }, unhealthyMinutes: -5, contextHeadroom: 7 });
  assert.deepEqual(c.tiers.deep, DEFAULT_CONFIG.tiers.deep);
  assert.deepEqual(c.tiers.fast, DEFAULT_CONFIG.tiers.fast);
  assert.deepEqual(c.tiers.critical, { model: 'x/y', thinking: 'max' });
  assert.equal(c.fallback.deep, 'fast');
  assert.equal(c.fallback.fast, 'critical');
  assert.equal(c.unhealthyMinutes, 10);
  assert.equal(c.contextHeadroom, 0.85);
  assert.deepEqual(validateConfig('junk').tiers, DEFAULT_CONFIG.tiers);
});

test('a confirmed answer ends a cooldown', () => {
  const health = createHealth(DEFAULT_CONFIG, () => 0);
  health.record('openai-codex', 429);
  assert.equal(health.healthy('openai-codex'), false);
  health.record('openai-codex', 200);
  assert.equal(health.healthy('openai-codex'), true);
});

test('a new feature that also fixes something is deep; a plain build fix stays fast', () => {
  assert.equal(classify('Implement a new command that fixes broken imports').tier, 'deep');
  assert.equal(classify('fix broken imports in the build').tier, 'fast');
});

test('a follow-up on a failing provider does not stay there', () => {
  const unhealthyGpt = p => p !== 'openai-codex';
  const d = decide(classify('ha'), { current: GPT, windowOf, healthy: unhealthyGpt });
  assert.equal(d.target.provider, 'opencode-go');
});

test('stream failures map to the status they stand for; other errors do not count', () => {
  assert.equal(streamErrorStatus('You have hit your ChatGPT usage limit'), 429);
  assert.equal(streamErrorStatus('429 Too Many Requests'), 429);
  assert.equal(streamErrorStatus('401 Unauthorized: token expired'), 401);
  assert.equal(streamErrorStatus('503 Service Unavailable'), 503);
  assert.equal(streamErrorStatus('Codex error: invalid_api_key'), 401);
  assert.equal(streamErrorStatus('Codex error: server_error'), 503);
  assert.equal(streamErrorStatus('Codex error: insufficient_quota'), 429);
  assert.equal(streamErrorStatus('Codex error: usage_limit_reached'), 429, 'structured code, no prose match');
  assert.equal(streamErrorStatus('context length exceeded'), 0);
  assert.equal(streamErrorStatus(undefined), 0);
});
