import { Board } from './board.mjs';
import { profiles, projectFile as defaultFile } from './main.mjs';
import { capacity, defaultPi, pi, RoutingRefusal } from './process.mjs';
import { Project } from './project.mjs';
import { digest, limited, requireThat, terminal } from './queue.mjs';
import { edit, inventory, planner, schedule, validatePlan, writer } from './engine.mjs';

export function runtime(projectFile = defaultFile, board = new Board()) {
  return { projectFile, profiles: () => profiles(projectFile), board, model: defaultPi, pi, capacity,
    project: (profile, job, dir) => new Project(profile, job, dir) };
}

async function checkpoint(q, io, job, status) {
  job.status = status;
  if (status !== 'blocked') delete job.reason;
  q.save(job);
  if (!job.card || job.phase === 'finish' || status === 'paused') return;
  try {
    if (status === 'cancelled') await io.board.note(job, 'cancel', 'Stopped before delivery; existing work retained.');
    else await io.board.note(job, 'blocked-' + job.phase, 'Blocked in ' + job.phase + '; see private Captain status.');
  } catch {
    job.boardNotice = 'unable to post ' + status + ' notification';
    q.save(job, { noticeOnly: true });
  }
}

async function advance(q, io, j) {
  const pending = q.hold(j.id);
  if (pending === 'cancel' || pending === 'pause') {
    return checkpoint(q, io, j, pending === 'pause' ? 'paused' : 'cancelled');
  }
  const save = () => q.save(j);
  function authorize() {
    const projects = io.profiles();
    const profile = Object.hasOwn(projects, j.project) && projects[j.project];
    requireThat(profile && (!j.policy || j.policy === digest(JSON.stringify(profile))), 'project missing or policy changed');
    return profile;
  }
  const profile = authorize();
  j.board = profile.board === undefined ? j.project : profile.board;
  const project = io.project(profile, j, q.dir(j.id));
  const board = io.board;
  const suspended = j.status === 'blocked';
  // A process loss in Factory is ambiguous. Never infer failure from a missing
  // response and never retry the push before reconciling the reviewed commit.
  if (j.phase === 'delivering') {
    if (await project.landed()) j.phase = 'finish';
    else {
      requireThat(suspended, 'delivery interrupted; inspect Factory before explicit resume');
      j.phase = 'ready';
    }
  }
  j.status = 'running';
  delete j.reason;
  j.policy ??= digest(JSON.stringify(profile));
  j.model ??= io.model();
  j.claims ??= {};
  const key = digest(JSON.stringify([j.project, j.policy, j.model]));
  save();
  for (;;) {
    const control = q.hold(j.id);
    if (control === 'pause' || control === 'cancel') {
      return checkpoint(q, io, j, control === 'pause' ? 'paused' : 'cancelled');
    }
    authorize();
    if (j.phase === 'work' && j.plan.every((_, i) => j.results[i])) {
      j.claims = {};
      j.phase = 'combine';
    }
    if (j.phase === 'plan' || j.phase === 'work' || j.phase === 'review') {
      j.resources = await io.capacity(profile.worker && j.phase === 'work' && !j.localOnly);
      j.resources.limitMiB = q.budget(key);
      if (!(j.resources.mac || j.resources.worker)) {
        j.status = 'waiting';
        j.reason = 'No eligible slots. The supervisor will retry.';
        save();
        return;
      }
    }
    switch (j.phase) {
      case 'plan': {
        j.base = await project.base();
        const manifest = await project.manifest();
        authorize();
        const usage = { limitMiB: j.resources.limitMiB };
        const { tasks } = await io.pi(j.model, 'mac', planner, { goal: j.goal, scope: profile.scope, ...inventory(manifest, j.goal) }, usage);
        q.observe(key, usage.peakMiB);
        validatePlan(tasks, profile.scope);
        j.plan = tasks;
        j.phase = profile.draft ? 'work' : 'track';
        break;
      }
      case 'track':
        await board.begin(j, save);
        j.phase = 'work';
        break;
      case 'work': {
        await board.fence(j);
        const now = Date.now();
        const hosts = schedule(j.plan, j.results, j.resources.mac, j.resources.worker, j.claims, now);
        if (!Object.keys(hosts).length) {
          requireThat(Object.values(j.claims).some(c => c.until > now), 'no eligible step');
          j.status = 'waiting';
          j.reason = 'Waiting for an interrupted writer claim to expire.';
          save();
          return;
        }
        // One consumer grants per-step leases longer than both process deadlines.
        for (const [i, host] of Object.entries(hosts)) j.claims[i] = { host, until: now + 16 * 60000 };
        save();
        // Wait for every in-flight writer. A rejected sibling must not cause a
        // checkpoint to be lost or a still-running writer to outlive its lease.
        const batch = await Promise.allSettled(Object.entries(hosts).map(async ([index, host]) => {
          const task = j.plan[index];
          const files = await project.sources([...task.files, ...task.read]);
          const handoffs = {};
          for (const parent of task.after) {
            const result = j.results[parent];
            Object.assign(files, result.output);
            if (result.note) handoffs[parent] = result.note;
          }
          authorize();
          const usage = { limitMiB: host === 'mac' ? j.resources.limitMiB : 3072 };
          const response = await io.pi(j.model, host, writer, { goal: j.goal, plan: j.plan, task, files, handoffs }, usage);
          requireThat(Date.now() < j.claims[index].until, 'writer lease expired');
          const note = limited(response.note, 500) ? response.note : undefined;
          j.results[index] = { host, output: edit(task, files, response.edits), note, peakMiB: usage.peakMiB };
          delete j.claims[index];
          if (host === 'mac') q.observe(key, usage.peakMiB);
          save();
        }));
        for (const i of Object.keys(hosts)) delete j.claims[i];
        for (const item of batch) if (item.status === 'rejected') {
          if (!(item.reason instanceof RoutingRefusal)) throw item.reason;
          j.localOnly = true; // Re-admit unfinished work under the Mac's current budget.
        }
        break;
      }
      case 'combine':
        await project.current();
        if (profile.draft) {
          const publish = await project.draft();
          authorize();
          if (control !== 'delivery') {
            try { q.seal(j.id); }
            catch (e) {
              if (['pause', 'cancel'].includes(q.hold(j.id))) continue;
              throw e;
            }
          }
          publish();
          for (const result of Object.values(j.results)) {
            delete result.output;
            delete result.note;
          }
          j.phase = 'unverified-patch';
          j.status = 'draft';
          save();
          return;
        }
        j.head = await project.candidate();
        j.phase = 'review';
        break;
      case 'review':
        await board.fence(j);
        authorize();
        j.review = await project.review(authorize);
        requireThat(j.review === j.head, 'review is stale');
        j.phase = 'ready';
        break;
      case 'ready': {
        await board.fence(j);
        await project.current();
        authorize();
        requireThat(j.review === j.head && j.head, 'candidate is not reviewed');
        if (control !== 'delivery') {
          try { q.seal(j.id); }
          catch (e) {
            if (['pause', 'cancel'].includes(q.hold(j.id))) continue;
            throw e;
          }
        }
        j.phase = 'delivering';
        save();
        let failure;
        try { await project.deliver(board, authorize, io.projectFile); } catch (e) { failure = e; }
        if (!await project.landed()) throw failure ?? new Error('delivery not confirmed');
        j.phase = 'finish';
        break;
      }
      case 'finish':
        requireThat(await project.landed(), 'lost remote ancestry');
        await project.cleanup();
        await board.finish(j);
        for (const result of Object.values(j.results)) {
          delete result.output;
          delete result.note;
        }
        j.status = 'delivered';
        j.phase = 'reviewed-dev';
        save();
        return;
      default: throw new Error('unknown phase');
    }
    save();
  }
}

// launchd runs exactly one consumer. A busy goal can't spend another goal's
// budget: each snapshot is finite, and blocked jobs require an explicit resume.
export async function drain(q, io) {
  for (const id of q.pending()) {
    const job = q.load(id);
    const stopped = ['blocked', 'paused'].includes(job.status) && !q.resuming(job) &&
      !['pause', 'cancel'].includes(q.hold(id));
    if (!terminal(job.status) && !stopped) {
      try { await advance(q, io, job); }
      catch (e) {
        job.reason = e instanceof SyntaxError || e.code ? 'invalid response or local I/O error' : e.message.slice(0, 180);
        await checkpoint(q, io, job, q.hold(id) === 'cancel' ? 'cancelled' : 'blocked');
      }
    }
    if (job.status !== 'waiting') q.sleep(id);
  }
}
