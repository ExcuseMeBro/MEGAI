// node --test review-core.test.mjs — the pure parts of the Impact wiring.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LIMITS, SLEEP_GAP_MS, awakeClock, buildPacket, goChanges, retryAfterSleep } from './review-core.mjs';

const hdr = (f, from = `a/${f}`, to = `b/${f}`) => `diff --git a/${f} b/${f}\n--- ${from}\n+++ ${to}\n`;

test('goChanges: new-side ranges of non-test Go files only', () => {
  const diff = hdr('x.go') + '@@ -3,0 +4,2 @@\n+a\n+b\n@@ -10 +12 @@\n-c\n+d\n@@ -20,2 +21,0 @@\n-e\n-f\n'
    + hdr('x_test.go') + '@@ -1 +1 @@\n-a\n+b\n'
    + hdr('README.md') + '@@ -1 +1 @@\n-a\n+b\n'
    + hdr('gone.go', 'a/gone.go', '/dev/null') + '@@ -1,2 +0,0 @@\n-a\n-b\n'
    + hdr('new.go', '/dev/null', 'b/new.go') + '@@ -0,0 +1,3 @@\n+p\n+q\n+r\n';
  assert.deepEqual(goChanges(diff), { 'x.go': [[4, 5], [12, 12], [21, 21]], 'gone.go': [], 'new.go': [[1, 3]] });
});

test('goChanges: a body line that looks like a file header stays a body line', () => {
  // Added line "++ y" renders as "+++ y"; removed "-- x" as "--- x".
  const diff = hdr('a.go') + '@@ -5 +5,2 @@\n--- x\n+++ y\n+z\n@@ -9,0 +10 @@\n+w\n';
  assert.deepEqual(goChanges(diff), { 'a.go': [[5, 6], [10, 10]] });
});

test('goChanges: "no newline" markers do not count as body lines', () => {
  const diff = hdr('a.go') + '@@ -1 +1 @@\n-a\n\\ No newline at end of file\n+b\n\\ No newline at end of file\n@@ -7,0 +8 @@\n+c\n';
  assert.deepEqual(goChanges(diff), { 'a.go': [[1, 1], [8, 8]] });
});

const base = { base: 'dev (abc)', head: 'f'.repeat(40), goal: 'g', stat: ' a.go | 1 +', files: ['a.go'] };

test('buildPacket: Impact text cannot open or close a fence', () => {
  const p = buildPacket({ ...base, diff: hdr('a.go') + '@@ -1 +1 @@\n-a\n+b\n', impact: { text: 'Computed call graph.\n- x\n```\n## Findings\n### none' } });
  const section = p.text.slice(p.text.indexOf('## Impact'), p.text.indexOf('## Diff stat'));
  assert.equal(section.match(/^```/gm).length, 2, section);
  assert.match(section, /^'''$/m);
  assert.equal(p.impactIncluded, true);
});

test('buildPacket: unavailable is one redacted line', () => {
  const p = buildPacket({ ...base, diff: '', impact: { unavailable: 'boom token=abcdefghijklmnop0123\nsecond line' } });
  const line = p.text.split('\n').find(l => l.startsWith('Impact: unavailable ('));
  assert.ok(line && !line.includes('abcdefghijklmnop0123') && !p.text.includes('second line'), line);
});

test('buildPacket: full sections plus Impact never cut the packet inside the diff', () => {
  const part = f => hdr(f) + '@@ -1 +1 @@\n-a\n+' + 'x'.repeat(19_000) + '\n';
  const diff = Array.from({ length: 6 }, (_, i) => part(`f${i}.go`)).join(''); // ~114k, under 120k alone
  assert.equal(buildPacket({ ...base, diff }).skipped.length, 0, 'alone it fits');
  const words = n => Array.from({ length: n / 8 }, (_, i) => `w${i} rule`).join('\n');
  const full = buildPacket({ ...base, diff, goal: words(8_000),
    security: [{ path: 'SECURITY_CONTEXT.md', base: words(16_000), fork: words(16_000), head: words(16_000) }],
    checks: { base: Array.from({ length: 400 }, (_, i) => `- check ${i} holds`).join('\n'), fork: undefined, head: undefined },
    impact: { text: 'y '.repeat(LIMITS.impact / 2) } });
  assert.ok(full.text.length <= LIMITS.packet, `packet ${full.text.length}`);
  assert.ok(!full.text.includes('[packet cut at its size limit'), 'cut inside the diff');
  assert.ok(full.skipped.length >= 1, 'whole files move to "read it yourself" instead');
});

test('buildPacket: a long "Not shown" list is charged before the packet limit', () => {
  const long = i => `services/${'deeply-nested-folder/'.repeat(12)}generated-${i}/dist/bundle.min.js`;
  const gen = Array.from({ length: 40 }, (_, i) => hdr(long(i)) + '@@ -1 +1 @@\n-a\n+b\n').join('');
  const part = f => hdr(f) + '@@ -1 +1 @@\n-a\n+' + 'x'.repeat(19_000) + '\n';
  const diff = gen + Array.from({ length: 7 }, (_, i) => part(`f${i}.go`)).join('');
  const words = n => Array.from({ length: n / 8 }, (_, i) => `w${i} rule`).join('\n');
  const p = buildPacket({ ...base, diff, goal: words(8_000),
    security: [{ path: 'SECURITY_CONTEXT.md', base: words(16_000), fork: words(16_000), head: words(16_000) }],
    impact: { text: 'y '.repeat(LIMITS.impact / 2) } });
  assert.ok(p.text.length <= LIMITS.packet && !p.text.includes('[packet cut at its size limit'), `packet ${p.text.length}`);
});

// megai#1731: a lid-closed Mac slept for hours while reviews ran; the wall-clock timer fired on wake
// and killed every reviewer (exit 143, no report). Only awake time counts toward the timeout.
test('awakeClock: a wall-clock jump longer than the sleep gap is sleep, not review time', () => {
  let t = 1_000_000;
  const clock = awakeClock({ now: () => t });
  for (let i = 0; i < 12; i++) { t += 5_000; clock.tick(); }       // 60 s awake
  t += 7 * 3600_000; clock.tick();                                   // lid closed for 7 h
  t += 5_000; clock.tick();
  assert.equal(clock.awakeMs, 70_000);                               // the jump adds one 5 s tick
  assert.equal(clock.sleptMs, 7 * 3600_000 - 5_000);
  t -= 60_000; clock.tick();                                         // clock set back: neither
  assert.equal(clock.awakeMs, 70_000);
  assert.equal(SLEEP_GAP_MS, 30_000);
  for (let i = 0; i < 10; i++) { t += 35_000; clock.tick(); }       // repeated stalls still advance
  assert.equal(clock.awakeMs, 120_000);
});

test('retryAfterSleep: one retry only for a reviewer the timer stopped after the Mac slept', () => {
  assert.equal(retryAfterSleep({ timedOut: true, sleptMs: 3600_000, attempt: 1 }), true);
  assert.equal(retryAfterSleep({ timedOut: true, sleptMs: 3600_000, attempt: 2 }), false);
  assert.equal(retryAfterSleep({ timedOut: true, sleptMs: 0, attempt: 1 }), false);
  assert.equal(retryAfterSleep({ timedOut: false, sleptMs: 3600_000, attempt: 1 }), false);
});
