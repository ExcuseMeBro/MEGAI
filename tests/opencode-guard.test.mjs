// The OpenCode guard plugin, driven through a fake plugin context against the repo's own
// test guard (the files the installed plugin imports from ~/.pi).
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { cpSync, mkdirSync, mkdtempSync, rmSync, utimesSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const tmp = mkdtempSync(join(tmpdir(), 'opencode-guard-'));
const home = join(tmp, 'home');
const extensions = join(home, '.pi/agent/extensions');
const realHome = process.env.HOME;
let plugin;

before(async () => {
  for (const name of ['megai-test-guard']) {
    cpSync(join(root, 'pi-config/agent/extensions', name), join(extensions, name), { recursive: true });
  }
  process.env.HOME = home;
  delete process.env.MEGAI_TEST_GUARD;
  delete process.env.MEGAI_DIFF_LIMIT;
  plugin = (await import(pathToFileURL(join(root, 'scripts/agent-hooks/opencode-guard.js')).href)).default;
});

after(() => {
  process.env.HOME = realHome;
  rmSync(tmp, { recursive: true, force: true });
});

// Returns a `shell` that behaves like OpenCode running the tool hook before a shell call.
async function session({ directory = tmp } = {}) {
  const hooks = {};
  await plugin.setup({
    location: { directory },
    tool: { hook: async (name, fn) => { hooks[name] = fn; } },
  });
  const run = (tool, input) => hooks['execute.before']({ tool, input, sessionID: 's', agent: 'build', messageID: 'm', id: 'c' });
  return { run, shell: (command, extra) => run('shell', { command, ...extra }) };
}

test('routine commands and other tools pass', async () => {
  const { shell, run } = await session();
  for (const command of ['ls -la', 'git status --short', 'git push origin --delete task/x', 'pytest -q']) await shell(command);
  await run('read', { path: '/etc/hosts' });
});

test('a push to dev that skips a test is refused, one that does not passes', async () => {
  const repo = join(tmp, 'repo');
  const git = (...args) => execFileSync('git', ['-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false', ...args], { env: { ...process.env, GIT_CONFIG_NOSYSTEM: '1' } });
  mkdirSync(join(repo, 'tests'), { recursive: true });
  execFileSync('git', ['init', '-q', '-b', 'dev', repo]);
  execFileSync('git', ['init', '-q', '--bare', join(tmp, 'remote.git')]);
  writeFileSync(join(repo, 'tests/a.test.js'), "it('adds', () => expect(1).toBe(1));\n");
  git('add', '.');
  git('commit', '-qm', 'base');
  git('remote', 'add', 'origin', join(tmp, 'remote.git'));
  git('push', '-q', 'origin', 'dev');
  writeFileSync(join(repo, 'a.js'), 'export const a = 1;\n');
  git('add', '.');
  git('commit', '-qm', 'feature');

  const { shell } = await session({ directory: tmp });
  await shell('git push origin dev', { workdir: repo });
  writeFileSync(join(repo, 'tests/a.test.js'), "it.skip('adds', () => expect(1).toBe(1));\n");
  git('commit', '-qam', 'skip');
  await assert.rejects(shell('git push origin dev', { workdir: repo }), /Test-Change:/);
  await assert.rejects(shell('git push origin dev', { workdir: 'repo' }), /Test-Change:/);
});

test('changed rules apply without reloading the plugin', async () => {
  const file = join(extensions, 'megai-test-guard/guard.mjs');
  const { shell } = await session();
  await shell('git push origin dev');
  writeFileSync(file, "export const guardEnabled = () => true;\nexport const findDevPushes = () => ['x'];\nexport const checkPush = () => ['y'];\nexport const blockReason = () => 'changed';\nexport const diffLimit = () => 0;\n");
  utimesSync(file, new Date(), new Date(Date.now() + 5000));
  await assert.rejects(shell('git push origin dev'), /changed/);
});
