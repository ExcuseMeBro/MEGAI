// Private launchd entry point, under the OS consumer.lock.
import { Queue } from './queue.mjs';
import { drain, runtime } from './service.mjs';
import { profiles, state } from './main.mjs';
import { readdirSync, existsSync } from 'node:fs';
import { join } from 'node:path';

const q = new Queue(state);
// Include an enqueue interrupted between committing the request and signalling launchd.
const pending = new Set(q.pending());
for (const id of readdirSync(q.jobs)) {
  if (/^[a-f0-9]{24}$/.test(id) && !pending.has(id) && existsSync(join(q.dir(id), 'state')) &&
      q.load(id).status === 'queued') q.signal(id);
}
await drain(q, runtime(profiles()));
