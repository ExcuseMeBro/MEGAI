#!/usr/bin/env node
// Explicit Mac installation. Never replace the user's selected project policy.
import { chmodSync, copyFileSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync,
  readlinkSync, renameSync, symlinkSync, writeFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { Queue, atomic, digest, privateDir, read, requireThat } from './queue.mjs';

const label = 'uz.megai.captain';
const appDir = home => join(home, '.local/share/megai-captain');
const store = home => join(home, '.local/state/megai-captain');

export function launchSpec(home, node) {
  return {
    Label: label,
    ProgramArguments: ['/usr/bin/lockf', '-k', '-t', '0', join(store(home), 'consumer.lock'),
      node, join(appDir(home), 'current/consume.mjs')],
    WorkingDirectory: store(home),
    EnvironmentVariables: {
      PI_CODING_AGENT: 'true', HOME: home, PATH: [join(home, '.kiri/bin'), dirname(node), join(home, '.pi/agent/bin'), join(home, '.local/bin'),
        '/opt/homebrew/bin', '/usr/local/bin', '/usr/bin', '/bin', '/usr/sbin', '/sbin'].join(':')
    },
    QueueDirectories: [join(store(home), 'wake')],
    RunAtLoad: true, ThrottleInterval: 30, ExitTimeOut: 45, ProcessType: 'Background',
    StandardErrorPath: join(store(home), 'supervisor.log')
  };
}

export function registerPrompt(settings, path) {
  settings.prompts ??= [];
  const before = settings.prompts.length;
  // Discovery and re-inclusion after the global !** exclusion are separate.
  for (const entry of [path, '+' + path]) {
    if (!settings.prompts.includes(entry)) settings.prompts.push(entry);
  }
  return before !== settings.prompts.length;
}

function install() {
  requireThat(process.platform === 'darwin' && Number(process.versions.node.split('.')[0]) >= 24, 'Mac + Node 24.2+ required');
  process.umask(0o077);
  const home = homedir(), repo = resolve(import.meta.dirname, '../..');
  const git = (...args) => execFileSync('git', args, { cwd: repo, encoding: 'utf8' }).trim();
  const version = git('rev-parse', 'HEAD');
  requireThat(git('symbolic-ref', '--short', 'HEAD') === 'dev' && git('rev-parse', 'origin/dev') === version &&
    !git('status', '--porcelain', '--', 'scripts/captain'), 'install only the delivered dev version');
  requireThat(read(join(repo, '.pi/project.json')).brokanProject === 'megai', 'wrong project');
  const guard = 'extensions/megai-test-guard/index.ts';
  requireThat(git('rev-parse', 'HEAD:pi-config/agent/' + guard) === git('hash-object', join(home, '.pi/agent', guard)) &&
    git('hook', 'list', 'pre-push').split('\n').includes('megai-ci') &&
    execFileSync(join(home, '.local/bin/megai-deliver'), ['--help'], { encoding: 'utf8' }).includes('--factory-base'),
  'install the delivered Pi test guard, megai-ci hook and megai-deliver before Captain');
  const spec = launchSpec(home, process.execPath);
  const plist = join(home, 'Library/LaunchAgents', label + '.plist');
  const xml = execFileSync('plutil', ['-convert', 'xml1', '-o', '-', '-'], { input: JSON.stringify(spec) });
  const q = new Queue(store(home));
  requireThat(!q.pending().length, 'wait for queued work before upgrading');
  const app = privateDir(appDir(home));
  const exe = join(home, '.local/bin/megai-captain');
  const target = join(app, 'current/main.mjs');
  const old = lstatSync(exe, { throwIfNoEntry: false });
  requireThat(!old || (old.isSymbolicLink() && readlinkSync(exe) === target), 'unmanaged executable');
  const protectedPi = join(home, '.local/bin/pi-takt');
  const launcher = join(app, 'current/pi-takt');
  const previous = lstatSync(protectedPi, { throwIfNoEntry: false });
  requireThat(!previous || previous.isSymbolicLink() && readlinkSync(protectedPi) === launcher, 'unmanaged pi-takt');
  execFileSync(join(home, '.local/bin/takt'), ['agent', '--help'], { stdio: 'ignore' });
  const settings = join(home, '.pi/agent/settings.json');
  const pi = read(settings);
  const config = join(privateDir(join(home, '.config/megai-captain')), 'projects.json');
  const backups = join(home, '.t3/backups');
  mkdirSync(backups, { recursive: true });
  const backup = mkdtempSync(join(backups, 'captain-'));
  copyFileSync(settings, join(backup, 'settings.json'));
  if (existsSync(plist)) copyFileSync(plist, join(backup, label + '.plist'));
  if (existsSync(config)) copyFileSync(config, join(backup, 'projects.json'));
  const next = mkdtempSync(join(app, version.slice(0, 12) + '-'));
  for (const file of ['captain.md', 'pi-takt', 'main.mjs', 'ursa.mjs', 'consume.mjs', 'board.mjs', 'process.mjs', 'queue.mjs',
    'engine.mjs', 'service.mjs', 'project.mjs', 'suite.mjs', 'verify.mjs', 'megai-check.sh']) {
    const source = join(import.meta.dirname, file);
    requireThat(git('rev-parse', 'HEAD:scripts/captain/' + file) === git('hash-object', source), 'unverified installer input');
    writeFileSync(join(next, file), readFileSync(source), { mode: 0o600 });
  }
  chmodSync(join(next, 'main.mjs'), 0o700);
  chmodSync(join(next, 'pi-takt'), 0o700);
  chmodSync(join(next, 'ursa.mjs'), 0o700);
  const destination = join(app, 'current');
  const domain = 'gui/' + process.getuid();
  const launch = (...args) => execFileSync('launchctl', args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] });
  let loaded;
  try { loaded = launch('print', domain + '/' + label); } catch { /* first install */ }
  if (loaded) {
    requireThat(loaded.includes(join(destination, 'consume.mjs')) && !loaded.includes('state = running'), 'service busy or unmanaged');
    launch('bootout', domain + '/' + label);
  }
  symlinkSync(next, next + '.link');
  renameSync(next + '.link', destination);
  if (!old) symlinkSync(target, exe);
  if (!previous) symlinkSync(launcher, protectedPi);
  const profile = { root: repo, origin: digest(git('remote', 'get-url', 'origin')), worker: true,
    scope: ['lib/', 'tests/', 'docs/', 'README.md'],
    verify: ['/bin/bash', join(destination, 'megai-check.sh')] };
  atomic(config, { megai: profile }, true);
  if (registerPrompt(pi, join(destination, 'captain.md'))) {
    writeFileSync(join(backup, 'new.json'), JSON.stringify(pi, null, 2) + '\n', { mode: 0o600, flush: true });
    renameSync(join(backup, 'new.json'), settings);
  }
  mkdirSync(dirname(plist), { recursive: true });
  writeFileSync(plist, xml, { mode: 0o600 });
  launch('bootstrap', domain, plist);
  requireThat(launch('print', domain + '/' + label).includes('consume.mjs'), 'launchd did not load Captain');
  console.log('Installed', version, label, 'backup:', backup);
}
if (import.meta.main) install();
