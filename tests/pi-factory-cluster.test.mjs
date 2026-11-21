import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { clusterLock } from '../pi-defaults/opt-in/factory/cluster.ts';

const service = fileURLToPath(new URL('../lib/factory_cluster.py', import.meta.url));
const prefix = 'MEGAI_FACTORY_CLUSTER_';
const alpha = 'a'.repeat(64);
const beta = 'b'.repeat(64);

test('Factory coordinates two workers, distinct projects and interrupted coordinator service', { timeout: 20000 }, async t => {
  const base = mkdtempSync(join(tmpdir(), 'pi-factory-cluster-'));
  const workers = join(base, 'workers.json');
  const state = join(base, 'state');
  const before = ['URL', 'TOKEN', 'WORKER'].map(key => [prefix + key, process.env[prefix + key]]);
  let server;
  async function stop() {
    if (!server || server.exitCode !== null || server.signalCode !== null) return;
    const exited = once(server, 'exit');
    server.kill();
    await exited;
  }
  t.after(async () => {
    await stop();
    for (const [key, value] of before) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    rmSync(base, { recursive: true, force: true });
  });
  writeFileSync(workers, JSON.stringify({
    'first': { token: alpha, projects: ['shared', 'other'] },
    'second': { token: beta, projects: ['shared'] },
  }), { mode: 0o600 });
  async function start() {
    server = spawn('python3', [service, '--state', state, 'serve', '--workers', workers, '--port', '0'], {
      stdio: ['ignore', 'pipe', 'inherit'],
    });
    const lines = createInterface({ input: server.stdout });
    try {
      const [port] = await Promise.race([
        once(lines, 'line'),
        once(server, 'exit').then(() => { throw new Error('Cluster coordinator did not start'); }),
      ]);
      const url = `http://127.0.0.1:${port}`;
      process.env[prefix + 'URL'] = url;
      return url;
    } finally {
      lines.close();
    }
  }
  function acquire(worker, token, project) {
    process.env[prefix + 'WORKER'] = worker;
    process.env[prefix + 'TOKEN'] = token;
    return clusterLock(project);
  }

  let url = await start();
  const contenders = await Promise.allSettled([acquire('first', alpha, 'shared'), acquire('second', beta, 'shared')]);
  const winners = contenders.filter(result => result.status === 'fulfilled');
  assert.equal(winners.length, 1);
  assert.match(contenders.find(result => result.status === 'rejected').reason.message, /holds shared/);
  const releaseOther = await acquire('first', alpha, 'other');
  await assert.rejects(acquire('second', beta, 'other'), /not allowed/);
  await assert.rejects(acquire('first', beta, 'shared'), /not allowed/);
  await releaseOther();
  await winners[0].value();

  const headers = {
    authorization: `Bearer ${alpha}`,
    'x-factory-worker': 'first',
    'x-factory-claim': '18e4ba11-8616-4ed8-affa-aa8a893b54af',
  };
  const request = (method, fields = headers) => fetch(`${url}/locks/shared`, { method, headers: fields });
  assert.equal((await request('PUT')).status, 204);
  assert.equal((await request('PUT')).status, 204);
  assert.equal((await request('DELETE', { ...headers, authorization: `Bearer ${beta}`, 'x-factory-worker': 'second' })).status, 409);
  await stop();
  await assert.rejects(acquire('second', beta, 'shared'), /coordinator unavailable/);
  url = await start();
  await assert.rejects(acquire('second', beta, 'shared'), /holds shared/);
  assert.equal((await request('DELETE')).status, 204);
  assert.equal((await request('DELETE')).status, 204);
  const release = await acquire('second', beta, 'shared');
  assert.equal((await request('DELETE')).status, 409);
  await release();
});
