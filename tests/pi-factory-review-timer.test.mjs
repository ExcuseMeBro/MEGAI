// megai#1731: Factory's outer bound on the reviewer counted wall time, so a lid-closed sleep
// stopped the review on wake. It now counts awake time only.
import assert from 'node:assert/strict';
import test from 'node:test';
import { awakeTimeout } from '../pi-defaults/opt-in/factory/review.ts';

const wait = ms => new Promise(r => setTimeout(r, ms));

test('awakeTimeout fires after the awake limit and ignores a sleep-sized clock jump', async () => {
  let t = 0;
  let fired = 0;
  const timer = awakeTimeout(() => { fired += 1; }, 30_000, { tickMs: 5, gapMs: 30_000, now: () => t });
  t += 10_000; await wait(15);                // 10 s awake
  t += 3 * 3600_000; await wait(15);          // 3 h asleep: one 5 ms tick counted
  assert.equal(fired, 0);
  t += 10_000; await wait(15);                // 20 s awake
  assert.equal(fired, 0);
  t += 9_995; await wait(15);                 // 30 s awake: fires
  assert.equal(fired, 1);
  t += 10_000; await wait(15);                // fires once only
  assert.equal(fired, 1);
  clearInterval(timer);
});
