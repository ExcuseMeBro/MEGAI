// Only megai-deliver invokes this, inside the per-repository Factory lock.
import { spawnSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { atomic, read, requireThat } from './queue.mjs';
import { run } from './process.mjs';
import { Board } from './board.mjs';

const file = process.argv[2];
const gate = read(file);
const tip = async () => (await run('git', ['rev-parse', 'HEAD'])).stdout.trim();
requireThat(await tip() === gate.head, 'wrong checkout');
const job = spawnSync('megai-task-resources', ['slot', '-t', '3600', '--', ...gate.verify],
  { stdio: 'inherit' });
if (job.status !== 0) process.exit(job.status || 1);
requireThat(await tip() === gate.head, 'suite changed checkout');
await new Board(gate.boardHome).fence(gate);
atomic(join(dirname(file), 'verified'), gate.head);
