import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync, mkdirSync, readdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { Queue } from '../scripts/captain/queue.mjs';

test('OpenBot: same key in two projects, no shell, scoped recovery, controls and verified dev only', t => {
  const home = mkdtempSync(join(tmpdir(), 'ursa-'));
  t.after(() => rmSync(home, { recursive: true, force: true }));
  const conf = join(home, '.config/megai-captain');
  mkdirSync(conf, { recursive: true, mode: 0o700 });
  const profile = { root: home, origin: '1'.repeat(64), scope: ['lib/'], worker: false,
    board: 'team', verify: ['node', '--test'], openbot: true };
  const unsafe = { ...profile };
  profile.verify = [process.execPath, join(import.meta.dirname, '../scripts/captain/suite.mjs'), join(home, 'suite.json'), 'a'.repeat(64)];
  const config = { megai: profile, 'team-api': profile, 'team-web': profile,
    'private-api': { ...profile, openbot: false } };
  const set = value => writeFileSync(join(conf, 'projects.json'), JSON.stringify(value), { mode: 0o600 });
  set(config);
  const q = new Queue(join(home, '.local/state/megai-captain'));
  const run = (args, input = '', extra = {}) => spawnSync(process.execPath,
    [join(import.meta.dirname, '../scripts/captain/ursa.mjs'), ...args.split(' ')], {
      cwd: home, input, encoding: 'utf8', timeout: 10000, env: { ...process.env, HOME: home, ...extra }
    });
  const ok = (args, input) => {
    const child = run(args, input);
    assert.equal(child.status, 0, child.stderr);
    return JSON.parse(child.stdout);
  };
  assert.deepEqual(ok('projects'), { megai: 'dev', 'team-api': 'dev', 'team-web': 'dev' });
  assert.deepEqual(ok('scope team-api'), { project: 'team-api', mode: 'dev', board: 'team', scope: ['lib/'] });
  assert.notEqual(run('scope private-api').status, 0);
  set({ ...config, direct: unsafe, broken: { ...profile, draft: true } });
  assert.deepEqual(ok('projects'), { megai: 'dev', 'team-api': 'dev', 'team-web': 'dev' });
  assert.notEqual(run('start direct unsafe --brief', 'refuse host tests').status, 0);
  assert.notEqual(run('scope broken').status, 0);
  set(config);
  const start = 'start team-api example --brief';
  const brief = "Median with tests; $(touch SHOULD_NOT_EXIST), ' and ; stay literal.\n";
  for (const args of ['start unknown id --brief', 'start team id --brief', 'start private-api id --brief',
    'start team-api ../x --brief', 'start team-api id --raw', 'start team-api id --brief extra', 'list']) {
    assert.notEqual(run(args, brief).status, 0);
  }
  assert.notEqual(run(start, 'x'.repeat(2049)).status, 0);
  assert.notEqual(run(start, brief, { MEGAI_FACTORY_PREP_WORKER: '1' }).status, 0);
  assert.deepEqual(q.pending(), []);
  const job = ok(start, brief), web = ok('start team-web example --brief', brief);
  assert.equal(job.status, 'queued');
  assert.notEqual(job.id, web.id);
  assert.equal(ok(start, brief).id, job.id);
  assert.notEqual(run(start, 'different').status, 0);
  assert.deepEqual(q.pending().sort(), [job.id, web.id].sort());
  const tickets = readdirSync(q.wake);
  assert.equal(ok('lookup team-api example').id, job.id);
  assert.equal(ok('lookup team-web example').id, web.id);
  assert.deepEqual(readdirSync(q.wake), tickets);
  assert.equal(q.load(job.id).goal, brief.trim());
  assert.equal(readdirSync(home).includes('SHOULD_NOT_EXIST'), false);
  assert.equal(JSON.stringify(job).includes('Median'), false);
  const manual = q.start('team-api', brief, 'ursa:reserved', profile);
  assert.notEqual(run('start team-api reserved --brief', brief).status, 0);
  assert.notEqual(run('lookup team-api reserved').status, 0);
  for (const action of ['status', 'pause', 'resume', 'cancel']) assert.notEqual(run(action + ' ' + manual).status, 0);
  assert.equal(ok('pause ' + job.id).control, 'pause');
  q.save({ ...q.load(job.id), status: 'paused' });
  set({ ...config, 'team-api': { ...profile, root: '/moved' } });
  assert.notEqual(run('resume ' + job.id).status, 0);
  set(config);
  ok('resume ' + job.id);
  assert.equal(q.resuming(q.load(job.id)), true);
  assert.equal(ok('cancel ' + job.id).control, 'cancel');
  assert.equal(ok('status ' + job.id).control, 'cancel');
  assert.equal(q.hold(manual), undefined);
  assert.equal(q.hold(web.id), undefined);
  q.save({ ...q.load(web.id), status: 'blocked', reason: 'invalid response: private payload /local' });
  const blocked = ok('status ' + web.id);
  assert.equal(blocked.blocker, 'inspect');
  assert.ok(!JSON.stringify(blocked).includes('private payload'));
  const sha = 'a'.repeat(40);
  q.save({ ...q.load(web.id), head: sha, review: sha, status: 'delivered', phase: 'reviewed-dev' });
  assert.notEqual(run('status ' + web.id).status, 0);
  const receipt = join(q.dir(web.id), 'verified');
  writeFileSync(receipt, JSON.stringify('b'.repeat(40)));
  assert.notEqual(run('status ' + web.id).status, 0);
  writeFileSync(receipt, JSON.stringify(sha));
  assert.equal(ok('lookup team-web example').dev, sha);
  const long = 'c'.repeat(64);
  q.save({ ...q.load(web.id), head: long, review: long });
  assert.notEqual(run('status ' + web.id).status, 0);
  writeFileSync(receipt, JSON.stringify(long));
  assert.equal(ok('lookup team-web example').dev, long);
  const old = ok('start megai prior --brief', brief);
  assert.equal(ok('lookup prior').id, old.id);
});
