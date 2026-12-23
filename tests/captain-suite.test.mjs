import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { digest } from '../scripts/captain/queue.mjs';

test('trusted suite: worker eligibility, immutable snapshots and long object IDs', async t => {
  const { verify } = await import('../scripts/captain/suite.mjs');
  const tmp = mkdtempSync(join(tmpdir(), 'captain-pins-'));
  t.after(() => rmSync(tmp, { recursive: true, force: true }));
  const file = join(tmp, 'suite.json'), build = join(tmp, 'test.Dockerfile');
  const bytes = 'FROM local-fixture';
  const spec = JSON.stringify([{ build, buildHash: digest(bytes), argv: ['node', '--test'], portable: true }]);
  writeFileSync(file, spec, { mode: 0o600 });
  writeFileSync(build, bytes, { mode: 0o600 });
  let remote = 0, local = 0;
  const mac = job => { local++; assert.equal(readFileSync(job.build, 'utf8'), bytes); };
  verify(file, digest(spec), 'd'.repeat(40), () => { remote++; return { status: 0 }; }, mac, false);
  assert.deepEqual([remote, local], [0, 1]);
  verify(file, digest(spec), 'e'.repeat(64), () => {
    writeFileSync(build, 'changed');
    return { status: 3, stdout: '', stderr: "worker: fleet mode is 'auto' and fixture does not answer, so this job runs on this Mac.\n" };
  }, mac, true);
  assert.equal(local, 2);
});

test('trusted suite: export-ignored test cannot turn a failing tree green', t => {
  const dir = mkdtempSync(join(tmpdir(), 'captain-archive-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const git = (...args) => execFileSync('git', args, { cwd: dir, stdio: 'ignore' });
  git('init', '-b', 'dev');
  mkdirSync(join(dir, 'tests'));
  writeFileSync(join(dir, 'tests/ok.test.mjs'), 'export {};');
  writeFileSync(join(dir, 'tests/full.test.mjs'), 'throw Error("must run")');
  writeFileSync(join(dir, '.gitattributes'), 'tests/full.test.mjs export-ignore\n');
  git('add', '.');
  git('-c', 'user.name=test', '-c', 'user.email=test@example.invalid', 'commit', '-m', 'fixture');
  const file = join(dir, 'suite.json');
  const spec = JSON.stringify([{ image: 'node:24', portable: true, argv: ['node', '--test'] }]);
  writeFileSync(file, spec, { mode: 0o600 });
  writeFileSync(join(dir, 'worker'), '#!/bin/sh\ntouch called\n', { mode: 0o700 });
  const script = join(import.meta.dirname, '../scripts/captain/suite.mjs');
  const projectFile = join(dir, 'projects.json'), gate = join(dir, 'gate');
  const profile = { root: dir, origin: '1'.repeat(64), worker: true, scope: ['tests/'],
    verify: [process.execPath, script, file, digest(spec)] };
  writeFileSync(projectFile, JSON.stringify({ demo: profile }), { mode: 0o600 });
  writeFileSync(gate, JSON.stringify({ project: 'demo', projectFile, policy: digest(JSON.stringify(profile)),
    head: execFileSync('git', ['rev-parse', 'HEAD'], { cwd: dir, encoding: 'utf8' }).trim() }));
  const res = spawnSync(process.execPath, [script, file, digest(spec)],
    { cwd: dir, env: { ...process.env, PATH: dir + ':' + process.env.PATH, MEGAI_CAPTAIN_GATE: gate } });
  assert.notEqual(res.status, 0);
  assert.throws(() => readFileSync(join(dir, 'called')), { code: 'ENOENT' });
});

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
  const check = () => verify(file, digest(spec), ref, launch, job => calls.push(['mac', ...job.argv]), true);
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

test('suite checks current enrollment between jobs and again before fallback', async t => {
  const { verify } = await import('../scripts/captain/suite.mjs');
  const tmp = mkdtempSync(join(tmpdir(), 'captain-fence-'));
  t.after(() => rmSync(tmp, { recursive: true, force: true }));
  const file = join(tmp, 'suite.json');
  const job = { image: 'node:24', portable: true, argv: ['node', '--test'] };
  const spec = JSON.stringify([{ ...job, portable: false }, job]);
  writeFileSync(file, spec, { mode: 0o600 });
  let revoked = false, sent = 0;
  const fence = () => { if (revoked) throw Error('revoked'); };
  assert.throws(() => verify(file, digest(spec), 'f'.repeat(40), () => {
    sent++; return { status: 0 };
  }, () => { revoked = true; }, true, fence), /revoked/);
  assert.equal(sent, 0);
  revoked = false;
  const calls = [];
  assert.throws(() => verify(file, digest(spec), 'f'.repeat(40), () => {
    revoked = true;
    return { status: 3, stdout: '', stderr: "worker: fleet mode is 'auto' and fixture does not answer, so this job runs on this Mac.\n" };
  }, () => calls.push('local'), true, fence), /revoked/);
  assert.deepEqual(calls, ['local']);
});

test('Kiri checkout includes export-ignored templates; never silently drops sensitive fixtures', async t => {
  const { materialize } = await import('../scripts/captain/suite.mjs');
  const tmp = mkdtempSync(join(tmpdir(), 'captain-tree-'));
  t.after(() => rmSync(tmp, { recursive: true, force: true }));
  const git = (...args) => execFileSync('git', args, { cwd: tmp, encoding: 'utf8' }).trim();
  git('init', '-q', '-b', 'dev');
  writeFileSync(join(tmp, '.env.example'), 'SYNTHETIC=1\n');
  writeFileSync(join(tmp, '.gitattributes'), '.env.example export-ignore\n');
  git('add', '.');
  git('-c', 'user.name=test', '-c', 'user.email=test@example.invalid', 'commit', '-m', 'fixture');
  const ref = git('rev-parse', 'HEAD');
  writeFileSync(join(tmp, 'case.pem'), 'synthetic test case');
  git('add', 'case.pem');
  git('-c', 'user.name=test', '-c', 'user.email=test@example.invalid', 'commit', '-m', 'fixture two');
  const src = join(tmp, 'checkout');
  mkdirSync(src);
  assert.throws(() => materialize(tmp, git('rev-parse', 'HEAD'), src, {}), /protected/);
  materialize(tmp, ref, src, {});
  assert.equal(readFileSync(join(src, '.env.example'), 'utf8'), 'SYNTHETIC=1\n');
});

test('coverage jobs cannot pass with missing reports on either route', async t => {
  const { verify } = await import('../scripts/captain/suite.mjs');
  const tmp = mkdtempSync(join(tmpdir(), 'captain-coverage-'));
  t.after(() => rmSync(tmp, { recursive: true, force: true }));
  const file = join(tmp, 'suite.json');
  const old = process.env.MEGAI_COVERAGE;
  process.env.MEGAI_COVERAGE = join(tmp, 'cov');
  t.after(() => { if (old === undefined) delete process.env.MEGAI_COVERAGE; else process.env.MEGAI_COVERAGE = old; });
  for (const portable of [true, false]) {
    const spec = JSON.stringify([{ coverage: true, image: 'node:24', portable, argv: ['node', '--test'] }]);
    writeFileSync(file, spec, { mode: 0o600 });
    assert.throws(() => verify(file, digest(spec), 'e'.repeat(40), () => ({ status: 0 }), () => {}, true), /coverage/);
  }
});

test('the live Kiri proof fails on either missing source, a missing test, or a non-isolated checkout', t => {
  const live = readFileSync(join(import.meta.dirname, 'captain-live.mjs'), 'utf8');
  const command = live.match(/'(test -s lib\/double\.mjs[^']*Kiri: isolated tree[^']*)'/)[1];
  const dir = mkdtempSync(join(tmpdir(), 'captain-proof-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const run = () => spawnSync('sh', ['-ec', command], { cwd: dir }).status;
  assert.notEqual(run(), 0);
  mkdirSync(join(dir, 'lib')); mkdirSync(join(dir, 'tests'));
  writeFileSync(join(dir, 'lib/double.mjs'), 'source');
  assert.notEqual(run(), 0);
  writeFileSync(join(dir, 'tests/triple.test.mjs'), 'test');
  assert.equal(run(), 0);
  mkdirSync(join(dir, '.git'));
  assert.notEqual(run(), 0);
});
