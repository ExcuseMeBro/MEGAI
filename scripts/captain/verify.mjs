// Only megai-deliver invokes this, inside the per-repository Factory lock.
import { spawnSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { profiles } from './main.mjs';
import { atomic, digest, read, requireThat } from './queue.mjs';
import { run } from './process.mjs';
import { Board } from './board.mjs';

const file = process.argv[2];
const gate = read(file);
function authorized() {
  const profile = profiles(gate.projectFile)[gate.project];
  requireThat(profile && digest(JSON.stringify(profile)) === gate.policy, 'profile revoked or changed');
}
const tip = async () => (await run('git', ['rev-parse', 'HEAD'])).stdout.trim();
requireThat(await tip() === gate.head, 'wrong checkout');
authorized();
const job = spawnSync('megai-task-resources', ['slot', '-t', '3600', '--',
  'megai-ci', 'run', gate.base, '--', ...gate.verify],
  { stdio: 'inherit' });
if (job.status !== 0) process.exit(job.status || 1);
requireThat(await tip() === gate.head, 'suite changed checkout');
await new Board(gate.boardHome).fence(gate);
authorized();
atomic(join(dirname(file), 'verified'), gate.head);
