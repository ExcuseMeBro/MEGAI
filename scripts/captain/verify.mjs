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
  requireThat(JSON.stringify(profile.verify) === JSON.stringify(gate.verify) && !profile.draft, 'suite mismatch');
  return profile;
}
const tip = async () => (await run('git', ['rev-parse', 'HEAD'])).stdout.trim();
requireThat(await tip() === gate.head, 'wrong checkout');
const profile = authorized();
// The outer slot guardian inherited Factory's lock and admitted us before this check.
const job = spawnSync('megai-ci', ['run', gate.base, '--', ...gate.verify],
  { stdio: 'inherit', env: { ...process.env, MEGAI_CAPTAIN_WORKER: profile.worker ? '1' : '0' } });
if (job.status !== 0) process.exit(job.status || 1);
requireThat(await tip() === gate.head, 'suite changed checkout');
await new Board(gate.boardHome).fence({ ...gate, board: authorized().board });
authorized();
atomic(join(dirname(file), 'verified'), gate.head);
