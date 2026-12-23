import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { digest } from '../scripts/captain/queue.mjs';

test('trusted suite: pinned recipe and SHA, local only on a confirmed preflight refusal, no test replay', async t => {
  const { verify } = await import('../scripts/captain/suite.mjs');
  const tmp = mkdtempSync(join(tmpdir(), 'captain-suite-'));
  t.after(() => rmSync(tmp, { recursive: true, force: true }));
  const file = join(tmp, 'suite.json');
  const script = ['node', '--test'];
  const spec = JSON.stringify([{ image: 'node:24', argv: script, portable: true }]);
  writeFileSync(file, spec, { mode: 0o600 });
  const ref = 'f'.repeat(40);
  let result = { status: 3, stdout: '', stderr: 'worker: image build failed' };
  const calls = [];
  function launch(cmd, args) {
    calls.push([cmd, ...args]);
    return result;
  }
  const check = () => verify(file, digest(spec), ref, launch, job => calls.push(['mac', ...job.argv]));
  assert.throws(check, /failed/);
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].slice(0, 4), ['worker', 'run', '--ref', ref]);
  result = { status: 3, stderr: "worker: fleet mode is 'auto' and fixture does not answer, so this job runs on this Mac.\n", stdout: '' };
  check();
  assert.deepEqual(calls.at(-1), ['mac', ...script]);
  result = { ...result, stdout: 'tests already started' };
  assert.throws(check, /failed/);
  assert.equal(calls.length, 4);
  result = { status: 0, stderr: '', stdout: '' };
  check();
  assert.equal(calls.length, 5);
  writeFileSync(file, spec + ' ');
  assert.throws(check, /changed/);
  assert.equal(calls.length, 5);
});
