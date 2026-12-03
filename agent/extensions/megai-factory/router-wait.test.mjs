// node --test router-wait.test.mjs — Factory's wait for an in-flight megai-model-router switch.
import assert from 'node:assert/strict';
import test from 'node:test';
import { untilSettledOrAborted } from './router-wait.ts';

const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };

test('waits until the switch lands (also when it fails)', async () => {
  for (const settle of ['resolve', 'reject']) {
    const d = deferred(); let done = false;
    const wait = untilSettledOrAborted(d.promise, new AbortController().signal).then(() => { done = true; });
    await new Promise(r => setImmediate(r));
    assert.equal(done, false);
    d[settle](new Error('x'));
    await wait;
    assert.equal(done, true);
  }
});

test('/factory stop ends the wait at once while the switch is still pending', async () => {
  const c = new AbortController();
  const wait = untilSettledOrAborted(new Promise(() => {}), c.signal);
  c.abort();
  await assert.rejects(wait);
  await assert.rejects(untilSettledOrAborted(Promise.resolve(), c.signal), 'already aborted');
});
