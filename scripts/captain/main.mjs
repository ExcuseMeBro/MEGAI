#!/usr/bin/env node
import { homedir } from 'node:os';
import { dirname, isAbsolute, join } from 'node:path';
import { lstatSync, realpathSync } from 'node:fs';
import { Queue, privateDir, read, requireThat } from './queue.mjs';

process.umask(0o077);
export const projectFile = join(homedir(), '.config/megai-captain/projects.json');
const state = join(homedir(), '.local/state/megai-captain');
const usage = 'megai-captain start PROJECT "GOAL" [KEY] | list | status|pause|resume|cancel ID';

function trustedSuite(argv) {
  try {
    return argv.length === 4 && realpathSync(argv[0]) === realpathSync(process.execPath) &&
      realpathSync(argv[1]) === join(import.meta.dirname, 'suite.mjs') &&
      isAbsolute(argv[2]) && /^[a-f0-9]{64}$/.test(argv[3]);
  } catch { return false; }
}

function profiles(file = projectFile) {
  privateDir(dirname(file));
  const st = lstatSync(file);
  requireThat(st.isFile() && st.uid === process.getuid() && !(st.mode & 0o077), 'need private projects.json');
  const projects = read(file);
  requireThat(projects && typeof projects === 'object' && !Array.isArray(projects), 'invalid registry');
  for (const [slug, p] of Object.entries(projects)) {
    // Invalid entries are not enrolled. An unrelated malformed alias must not stop other jobs.
    if (!(p && typeof p.root === 'string' && /^[a-z0-9][a-z0-9-]{0,63}$/.test(slug) && isAbsolute(p.root) &&
      /^[a-f0-9]{64}$/.test(p.origin) && Array.isArray(p.scope) && p.scope.length &&
      p.scope.every(s => typeof s === 'string' && s.length && !s.startsWith('/')) &&
      (p.draft === true ? p.worker === false && p.board === null && !p.sideDev && p.verify === undefined :
        p.draft === undefined && Array.isArray(p.verify) && p.verify.length && p.verify.every(s => typeof s === 'string' && s)) &&
      (p.openbot === undefined || typeof p.openbot === 'boolean') &&
      (p.sideDev === undefined || typeof p.sideDev === 'boolean') &&
      (p.board == null || typeof p.board === 'string' && /^[a-z0-9][a-z0-9-]{0,63}$/.test(p.board)) &&
      typeof p.worker === 'boolean' &&
      (!p.openbot || p.draft || p.worker || trustedSuite(p.verify)))) delete projects[slug];
  }
  return projects;
}

export function checkGate() {
  requireThat(process.env.MEGAI_FACTORY_PREP_WORKER !== '1' && !(Number(process.env.MEGAI_DIFF_LIMIT) > 0),
    'Captain cannot inherit an active session gate');
}

async function main([action, target, goal, key, ...extra]) {
  if (action === '--help') return usage;
  if (action === 'request' && target && goal === undefined) {
    const match = /^(?:start\s+([a-z0-9-]+)\s+([\s\S]+)|(status|pause|cancel|resume)\s+([a-f0-9]{24})|list)$/.exec(decodeURIComponent(target).trim());
    requireThat(match, usage);
    return main(match[1] ? ['start', match[1], match[2]] : [match[3] ?? 'list', match[4]]);
  }
  if (action === 'start' || action === 'resume') checkGate();
  const q = new Queue(state);
  if (action === 'list' && target === undefined) return q.list();
  if (action === 'start' && !extra.length) {
    const config = profiles();
    requireThat(Object.hasOwn(config, target), 'not an enrolled project');
    return q.status(q.start(target, goal, key, config[target]));
  }
  if (['status', 'pause', 'resume', 'cancel'].includes(action) && goal === undefined) {
    if (action !== 'status') q.control(target, action);
    return q.status(target);
  }
  throw new Error(usage);
}

if (import.meta.main) try {
  const result = await main(process.argv.slice(2));
  if (result !== undefined) console.log(JSON.stringify(result));
} catch (e) {
  console.error(e.code === 'ENOENT' ? 'Missing goal or installation' :
    e instanceof SyntaxError || e.code || e.status ? 'Captain configuration or I/O error' : e.message);
  process.exitCode = 1;
}

export { profiles, state };
