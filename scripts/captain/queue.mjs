// One launchd consumer. Clients can only enqueue and request checkpoint controls.
// Complete immutable requests precede tickets. A crash leaves the ticket for recovery.
import { existsSync, linkSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { createHash, randomUUID } from 'node:crypto';

export const digest = value => createHash('sha256').update(value).digest('hex');
export const read = path => JSON.parse(readFileSync(path, 'utf8'));
export function requireThat(ok, reason) { if (!ok) throw new Error(reason); }
export function limited(value, n) {
  return typeof value === 'string' && value.trim() && value.length <= n && !/[\x00-\x08\x0b-\x1f\x7f]/.test(value);
}
export function privateDir(path) {
  mkdirSync(path, { recursive: true, mode: 0o700 });
  const s = statSync(path);
  requireThat(s.uid === process.getuid() && !(s.mode & 0o077), 'need a private directory');
  return path;
}
export function atomic(path, value, once = false) {
  const temp = path + '.' + randomUUID();
  try {
    writeFileSync(temp, JSON.stringify(value), { mode: 0o600, flag: 'wx', flush: true });
    if (once) linkSync(temp, path);
    else renameSync(temp, path);
    return true;
  } catch (e) {
    if (once && e.code === 'EEXIST') return false;
    throw e;
  } finally { rmSync(temp, { force: true }); }
}
export const objectId = /^[0-9a-f]{40}(?:[0-9a-f]{24})?$/;
export const requestId = (project, key, goal) =>
  digest(JSON.stringify([project, key || null, key ? null : goal])).slice(0, 24);
const valid = id => typeof id === 'string' && /^[0-9a-f]{24}$/.test(id);
export const terminal = status => ['delivered', 'cancelled', 'draft'].includes(status);

export class Queue {
  constructor(root) {
    this.root = privateDir(root);
    this.jobs = privateDir(join(root, 'jobs'));
    this.wake = privateDir(join(root, 'wake'));
    this.tickets = [];
  }
  history(key) {
    requireThat(/^[0-9a-f]{64}$/.test(key), 'invalid history key');
    const file = join(this.root, 'memory-' + key);
    return { file, peaks: existsSync(file) ? read(file) : [] };
  }
  budget(key) {
    // One Mac slot budgets 3 GiB. Right-size text-only Pi subprocesses, never
    // increase this ceiling or use proposal measurements to limit test suites.
    const { peaks } = this.history(key);
    return peaks.length >= 3 && Math.max(...peaks) <= 1024 ? 2048 : 3072;
  }
  observe(key, peak) {
    if (!Number.isSafeInteger(peak) || peak <= 0) return;
    const { file, peaks } = this.history(key);
    atomic(file, [...peaks.slice(-15), peak]);
  }
  dir(id) {
    requireThat(valid(id), 'expected a 24-character goal ID');
    return join(this.jobs, id);
  }
  load(id) { return read(join(this.dir(id), 'state')); }
  save(job, { noticeOnly = false } = {}) {
    // An operator can already have issued resume while a notification was pending.
    if (!noticeOnly) job.updated = Math.max(Date.now(), job.updated + 1);
    atomic(join(this.dir(job.id), 'state'), job);
  }
  start(project, goal, key, profile, channel) {
    requireThat(typeof project === 'string' && /^[a-z0-9][a-z0-9-]{0,63}$/.test(project), 'invalid project');
    requireThat(limited(goal, 3000) && (!key || /^[a-zA-Z0-9._:-]{1,96}$/.test(key)), 'invalid goal/key');
    goal = goal.trim();
    const id = requestId(project, key, goal);
    const path = join(privateDir(this.dir(id)), 'state');
    const created = Date.now();
    atomic(path, { id, project, goal, channel, created, updated: created, policy: profile && digest(JSON.stringify(profile)),
      phase: 'plan', status: 'queued', results: {} }, true);
    const job = this.load(id);
    requireThat(job.goal === goal && job.project === project && job.channel === channel, 'key already used for a different goal');
    if (job.status === 'queued') this.signal(id);
    return id;
  }
  signal(id) {
    // Never coalesce a new resume with a ticket being acknowledged by another process.
    writeFileSync(join(this.wake, id + '.' + randomUUID()), '', { flag: 'wx', mode: 0o600 });
  }
  pending() {
    this.tickets = readdirSync(this.wake).filter(n => valid(n.split('.')[0]));
    return [...new Set(this.tickets.map(n => n.split('.')[0]))]
      .sort((a, b) => this.load(a).created - this.load(b).created);
  }
  sleep(id) {
    for (const file of this.tickets) if (file.startsWith(id + '.')) rmSync(join(this.wake, file), { force: true });
  }
  // Every control transition competes for the same next immutable slot using
  // link(2). A stale client can never unlink another client's decision. Neither
  // cancellation nor a delivery seal has a successor, even after a restart.
  cursor(id) {
    const dir = this.dir(id);
    let action;
    for (let i = 0; ; i++) {
      const file = join(dir, 'control.' + i);
      try { action = read(file); }
      catch (e) {
        if (e.code !== 'ENOENT') throw e;
        return { file, action: action === 'resume' ? undefined : action };
      }
    }
  }
  hold(id) { return this.cursor(id).action; }
  seal(id) {
    const { file, action } = this.cursor(id);
    requireThat(!action && atomic(file, 'delivery', true), 'delivery fenced by ' + this.hold(id));
  }
  resuming(job) {
    const path = join(this.dir(job.id), 'resume');
    return existsSync(path) && read(path) === job.updated;
  }
  control(id, action) {
    const { file, action: held } = this.cursor(id);
    const job = this.load(id);
    requireThat(!terminal(job.status), 'goal already closed');
    if (action === 'resume') {
      requireThat(['paused', 'blocked'].includes(job.status) && held !== 'cancel', 'not paused or blocked');
      if (held === 'pause') requireThat(atomic(file, action, true), 'another control won');
      atomic(join(this.dir(id), 'resume'), job.updated);
    } else {
      requireThat(['pause', 'cancel'].includes(action), 'unknown control');
      requireThat(held !== 'delivery', 'delivery already sealed');
      if (held !== action) requireThat(held !== 'cancel' && atomic(file, action, true), 'another control won');
    }
    this.signal(id);
  }
  status(id) {
    const { project, goal, status, phase, reason, card, base, head, plan, results, claims, updated, review, resources, boardNotice } = this.load(id);
    const tasks = plan?.map(({ name, after, files }, index) => ({ name, after, files,
      host: results[index]?.host ?? claims?.[index]?.host, complete: !!results[index],
      reservedUntil: claims?.[index] && new Date(claims[index].until).toISOString(),
      peakMiB: results[index]?.peakMiB }));
    return { id, project, goal, card, status, phase, reason, tasks, base, head, review, resources, boardNotice,
      control: terminal(status) ? undefined : this.hold(id), updated: new Date(updated).toISOString() };
  }
  list() {
    return readdirSync(this.jobs).filter(id => valid(id) && existsSync(join(this.dir(id), 'state')))
      .map(id => this.status(id)).sort((a, b) => b.updated.localeCompare(a.updated)).slice(0, 25);
  }
}
