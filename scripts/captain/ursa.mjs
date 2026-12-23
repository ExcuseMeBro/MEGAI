#!/opt/homebrew/bin/node
// Outgoing calls from the owner's local OpenBot workspace, not a network API.
// Only the initial brief crosses into Captain. Never return raw goals, paths,
// tool errors, source, other clients' jobs or unverified commits to the chat.
import { execFileSync } from 'node:child_process';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { checkGate, profiles, state } from './main.mjs';
import { digest, objectId, Queue, read, requestId, requireThat } from './queue.mjs';

async function brief() {
  const chunks = [];
  let bytes = 0;
  for await (const chunk of process.stdin) {
    bytes += chunk.length;
    requireThat(bytes <= 2048, 'brief too large');
    chunks.push(chunk);
  }
  return new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks)).trim();
}

function key(slug) {
  requireThat(slug && /^[a-z0-9][a-z0-9_-]{0,79}$/.test(slug), 'invalid key');
  return 'ursa:' + slug;
}

function enrolled(project) {
  const config = profiles();
  requireThat(Object.hasOwn(config, project) && config[project].openbot === true, 'not enrolled');
  return config[project];
}

async function request([action, target, slug, flag, ...extra]) {
  if (action === 'start' || action === 'resume') checkGate();
  if (['health', 'projects'].includes(action) && target === undefined) {
    const routes = Object.entries(profiles()).filter(([, p]) => p.openbot === true);
    if (action === 'projects') return Object.fromEntries(routes.map(([k, p]) => [k, p.draft ? 'draft' : 'dev']));
    const info = execFileSync('/bin/launchctl', ['print', 'gui/' + process.getuid() + '/uz.megai.captain'],
      { encoding: 'utf8', timeout: 5000, stdio: ['ignore', 'pipe', 'pipe'] });
    requireThat(info.includes(join(homedir(), '.local/share/megai-captain/current/consume.mjs')) && routes.length,
      'not ready');
    return { captain: 'ready', channel: 'Ursa', projects: routes.length,
      dev: routes.filter(([, p]) => !p.draft).length, inbound: false };
  }
  if (action === 'scope' && target && slug === undefined) {
    const p = enrolled(target);
    return { project: target, mode: p.draft ? 'draft' : 'dev',
      board: p.board === undefined ? target : p.board, scope: p.scope };
  }
  const q = new Queue(state);
  let id;
  if (action === 'start' && flag === '--brief' && !extra.length) {
    const text = await brief();
    id = q.start(target, text, key(slug), enrolled(target), 'ursa');
  } else if (action === 'lookup' && flag === undefined) {
    const project = slug === undefined ? 'megai' : target;
    id = requestId(project, key(slug ?? target));
  } else {
    requireThat(['status', 'pause', 'resume', 'cancel'].includes(action) && slug === undefined, 'invalid request');
    id = target;
  }
  const saved = q.load(id);
  requireThat(saved.channel === 'ursa' && saved.id === id, 'wrong channel');
  if (action === 'resume') {
    requireThat(saved.policy === digest(JSON.stringify(enrolled(saved.project))), 'changed enrollment');
  }
  if (['pause', 'resume', 'cancel'].includes(action)) q.control(id, action);
  const job = q.status(id);
  const result = { id, project: job.project, status: job.status, phase: job.phase, control: job.control,
    card: job.card, total: job.tasks?.length, complete: job.tasks?.filter(t => t.complete).length,
    updated: job.updated };
  if (job.status === 'delivered') {
    requireThat(objectId.test(job.head) && job.head === job.review &&
      read(join(q.dir(id), 'verified')) === job.head, 'missing verification');
    result.dev = job.head;
  }
  if (job.status === 'draft') result.unverified = 'proposal.patch';
  if (job.status === 'blocked') {
    const kinds = [['repository', /origin|checkout|dev moved|candidate branch/],
      ['enrollment', /profile|policy/], ['tracking', /Brokan|board/],
      ['review', /review/], ['verification', /Factory|suite|verification/],
      ['scope', /scope|step context|plan|large|unsafe path/], ['runner', /Pi|worker|timeout/]];
    result.blocker = kinds.find(([, pattern]) => pattern.test(job.reason))?.[0] ?? 'inspect';
    result.inspect = '/captain status ' + id;
  }
  return result;
}

if (import.meta.main) try {
  console.log(JSON.stringify(await request(process.argv.slice(2))));
} catch {
  console.error('Ursa: refused or unavailable. Check projects, status ID or lookup PROJECT KEY. Do not resubmit.');
  process.exitCode = 1;
}
