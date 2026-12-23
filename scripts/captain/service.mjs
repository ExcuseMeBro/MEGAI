import { Board } from './board.mjs';
import { profiles, projectFile as defaultFile } from './main.mjs';
import { capacity, defaultPi, pi, RoutingRefusal } from './process.mjs';
import { Project } from './project.mjs';
import { digest, requireThat, terminal } from './queue.mjs';
import { edit, planner, schedule, validatePlan, writer } from './engine.mjs';

export function runtime(projectFile = defaultFile, board = new Board()) {
  return { projectFile, profiles: () => profiles(projectFile), board, model: defaultPi, pi, capacity,
    project: (profile, job, dir) => new Project(profile, job, dir) };
}

async function advance(q, io, j) {
  const save = () => q.save(j);
  function authorize() {
    const projects = io.profiles();
    const profile = Object.hasOwn(projects, j.project) && projects[j.project];
    requireThat(profile && (!j.policy || j.policy === digest(JSON.stringify(profile))), 'project missing or policy changed');
    return profile;
  }
  const profile = authorize();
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
  save();
  for (;;) {
    const control = q.hold(j.id);
    if (control === 'pause' || control === 'cancel') {
      if (control === 'cancel' && j.card) await board.note(j, 'cancel', 'Stopped before delivery; existing work retained.');
      j.status = control === 'pause' ? 'paused' : 'cancelled';
      save();
      return;
    }
    authorize();
    if (j.phase === 'work' && j.plan.every((_, i) => j.results[i])) {
      delete j.hosts;
      j.phase = 'combine';
    }
    if (j.phase === 'plan' || j.phase === 'work' || j.phase === 'review') {
      j.resources = await io.capacity(profile.worker && j.phase === 'work' && !j.localOnly);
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
        const { tasks } = await io.pi(j.model, 'mac', planner, { goal: j.goal, scope: profile.scope, manifest });
        validatePlan(tasks, profile.scope);
        j.plan = tasks;
        j.phase = 'track';
        break;
      }
      case 'track':
        await board.begin(j, save);
        j.phase = 'work';
        break;
      case 'work': {
        await board.fence(j);
        const hosts = schedule(j.plan, j.results, j.resources.mac, j.resources.worker);
        requireThat(Object.keys(hosts).length, 'no eligible step');
        j.hosts = hosts;
        save();
        // Wait for every in-flight writer. A rejected sibling must not cause a
        // checkpoint to be lost or a still-running writer to outlive its lease.
        const batch = await Promise.allSettled(Object.entries(hosts).map(async ([index, host]) => {
          const task = j.plan[index];
          const files = await project.sources([...task.files, ...task.read]);
          for (const parent of task.after) Object.assign(files, j.results[parent].output);
          authorize();
          const response = await io.pi(j.model, host, writer, { goal: j.goal, plan: j.plan, task, files });
          j.results[index] = { host, output: edit(task, files, response.edits) };
          save();
        }));
        delete j.hosts;
        for (const item of batch) if (item.status === 'rejected') {
          if (!(item.reason instanceof RoutingRefusal)) throw item.reason;
          j.localOnly = true; // Re-admit unfinished work under the Mac's current budget.
        }
        break;
      }
      case 'combine':
        await project.current();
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
        for (const result of Object.values(j.results)) delete result.output;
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
        job.status = 'blocked';
        job.reason = e instanceof SyntaxError || e.code ? 'invalid response or local I/O error' : e.message.slice(0, 180);
        if (job.card && job.phase !== 'finish') {
          try { await io.board.note(job, 'blocked-' + job.phase, 'Blocked in ' + job.phase + '; see private Captain status.'); }
          catch { job.boardNotice = 'unable to post blocker'; }
        }
        q.save(job);
      }
    }
    if (job.status !== 'waiting') q.sleep(id);
  }
}
