// Only the Mac writes the board, using the public stdio interface. There is no
// background scan for work and card titles/descriptions cannot authorize a run.
import { randomUUID } from 'node:crypto';
import { run } from './process.mjs';
import { requireThat } from './queue.mjs';

export class Board {
  constructor(home) { this.home = home; }

  async call(name, args) {
    const input = [
      { id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {},
        clientInfo: { name: 'captain', version: '1' } } },
      { method: 'notifications/initialized' },
      { id: 2, method: 'tools/call', params: { name, arguments: args } }
    ].map(m => JSON.stringify({ jsonrpc: '2.0', ...m }) + '\n').join('');
    const { stdout } = await run('brokan', ['mcp', '--local', ...(this.home ? ['--home', this.home] : [])],
      { input, timeout: 30000 });
    const row = stdout.trim().split('\n').map(line => JSON.parse(line)).find(m => m.id === 2);
    const text = row?.result?.content?.[0]?.text;
    requireThat(!row?.result?.isError && typeof text === 'string', 'Brokan ' + name + ' failed');
    return text;
  }
  async begin(job, save) {
    const project = job.board === undefined ? job.project : job.board;
    if (!job.intent) {
      job.intent = randomUUID();
      job.title = 'Captain ' + job.id + (project !== job.project ? ' [' + job.project + ']' : '') + ': ' + job.goal.replace(/\s+/g, ' ').slice(0, 75).trim();
      job.brief = [job.goal, '', 'Acceptance / plan:', ...job.plan.map((t, i) =>
        (i + 1) + '. ' + t.name + ' — ' + t.files.join(', ')),
        'Independent review, trusted suite, verified origin/dev. Only user sets done.', 'Run ' + job.intent].join('\n');
      save(); // a lost create response must never cause a second create
      if (project === null) return;
      const response = await this.call('create_task', { project, title: job.title,
        description: job.brief, status: 'doing' });
      const id = /^Created ([a-z0-9-]+#\d+) in doing:/.exec(response)?.[1];
      requireThat(id?.startsWith(project + '#'), 'Brokan did not confirm creation');
      job.card = id;
      save();
    } else if (project === null) return;
    else if (!job.card) {
      const list = await this.call('list_tasks', { project, status: 'all' });
      const hits = list.split('\n').filter(line => line.includes('] ' + job.title));
      requireThat(hits.length === 1, 'uncertain Brokan create; reconcile before continuing');
      const id = hits[0].split(' ')[0];
      requireThat(id.startsWith(project + '#') && /^[a-z0-9-]+#\d+$/.test(id), 'invalid recovery card');
      job.card = id;
      await this.fence(job);
      save();
    }
    await this.note(job, 'start', 'Pi/default → isolated proposals → independent review → Factory dev.');
  }
  async fence(job, statuses = ['doing']) {
    if (job.board === null) {
      requireThat(!job.card, 'unexpected board claim');
      return;
    }
    requireThat(job.card?.startsWith((job.board ?? job.project) + '#'), 'wrong board');
    const data = await this.call('get_task', { id: job.card });
    const [title, line] = data.split('\n');
    const status = /^status: ([a-z-]+),/.exec(line)?.[1];
    const expected = title + '\n' + line + '\n\n' + job.brief;
    requireThat(statuses.includes(status) && title === job.card + ' ' + job.title &&
      (data.trimEnd() === expected || data.startsWith(expected + '\n\nComments (')),
      'Brokan ownership or brief changed');
    return data;
  }
  async note(job, event, message) {
    const data = await this.fence(job);
    const mark = '[captain:' + job.id + ':' + event + ']';
    if (!data.includes(mark)) await this.call('add_comment', { id: job.card, body: mark + ' ' + message });
  }
  async finish(job) {
    if (job.board === null) return this.fence(job);
    const task = await this.fence(job, ['doing', 'review']);
    if (task.split('\n')[1].startsWith('status: doing,')) {
      await this.note(job, 'delivery', 'PASS independent Pi review + Factory verification + origin/dev ancestry + cleanup — ' +
        job.head + '. NOT CHECKED: main (dev only).');
      // Brokan 0.2 has no conditional update. Re-read after the external
      // comment request and stop on any observed conflict; never force/retry.
      await this.fence(job);
      await this.call('update_task', { id: job.card, status: 'review' });
    }
    const final = await this.fence(job, ['review']);
    requireThat(final.includes('[captain:' + job.id + ':delivery]') && final.includes(job.head), 'missing delivery evidence');
  }
}
