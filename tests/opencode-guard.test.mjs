// The OpenCode guard plugin, driven through a fake plugin context against the repo's own
// action boundary and test guard (the files the installed plugin imports from ~/.pi).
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
  for (const name of ['megai-action-boundary', 'megai-test-guard']) {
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

// Returns a `run` that behaves like OpenCode: the tool hook, then the permission the plugin
// asks for goes through the evaluate hook, starting from the session's "allow everything".
async function session({ reply = 'reject', directory = tmp } = {}) {
  const hooks = {};
  const asked = [];
  await plugin.setup({
    location: { directory },
    tool: { hook: async (name, fn) => { hooks[name] = fn; } },
    permission: {
      hook: async (name, fn) => { hooks[name] = fn; },
      assert: async (request) => {
        const event = { ...request, effect: 'allow' };
        await hooks.evaluate(event);
        asked.push(event);
        if (event.effect === 'ask' && reply === 'reject') throw new Error('permission.rejected');
      },
    },
  });
  const run = (tool, input) => hooks['execute.before']({ tool, input, sessionID: 's', agent: 'build', messageID: 'm', id: 'c' });
  return { run, asked, hooks, shell: (command, extra) => run('shell', { command, ...extra }) };
}

test('routine commands and other tools run without a prompt', async () => {
  const { shell, run, asked } = await session();
  for (const command of ['ls -la', 'git status --short', 'git push origin --delete task/x', 'pytest -q']) await shell(command);
  await run('read', { path: '/etc/hosts' });
  await run('brokan_get_task', { id: 'x#1' });
  assert.equal(asked.length, 0);
});

test('a reserved action asks even where the session allows everything', async () => {
  const { shell, asked } = await session();
  const command = 'cd . && git push origin HEAD:main';
  await assert.rejects(shell(command), /permission\.rejected/);
  assert.equal(asked.length, 1);
  assert.equal(asked[0].effect, 'ask');
  assert.equal(asked[0].action, 'shell');
  assert.deepEqual(asked[0].resources, [command]);
  assert.match(asked[0].message, /MEGAI action boundary: publish needs explicit user approval/);
  assert.equal(asked[0].source.id, 'c');
});

test('an approved reserved action runs', async () => {
  const { shell, asked } = await session({ reply: 'once' });
  for (const command of ['git reset --hard HEAD~1', 'sudo rm x', 'git tag v1.0']) await shell(command);
  assert.equal(asked.length, 3);
});

test('deleting a Brokan task asks', async () => {
  const { run, asked } = await session();
  await assert.rejects(run('brokan_delete_task', { id: 'x#1' }), /permission\.rejected/);
  assert.equal(asked[0].action, 'brokan_delete_task');
});

test('a broad process stop is refused without a prompt', async () => {
  const { shell, asked } = await session({ reply: 'once' });
  await assert.rejects(shell('pkill -f node'), /broad process stop blocked/);
  assert.equal(asked.length, 0);
});

test("the permissions OpenCode asks on its own are left alone", async () => {
  const { hooks } = await session();
  for (const metadata of [undefined, { input: {} }]) {
    const event = { action: 'shell', resources: ['ls'], metadata, effect: 'allow' };
    await hooks.evaluate(event);
    assert.equal(event.effect, 'allow');
  }
  const denied = { metadata: { megaiGuard: 'publish' }, effect: 'deny' };
  await hooks.evaluate(denied);
  assert.equal(denied.effect, 'deny');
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
  const file = join(extensions, 'megai-action-boundary/boundary.mjs');
  const { shell, asked } = await session();
  await shell('ls');
  writeFileSync(file, "export const classify = () => ({ risk: 'approval', category: 'changed' });\n");
  utimesSync(file, new Date(), new Date(Date.now() + 5000));
  await assert.rejects(shell('ls'), /permission\.rejected/);
  assert.match(asked[0].message, /changed/);
});

test('an unloadable boundary asks instead of waving the call through', async () => {
  rmSync(join(extensions, 'megai-action-boundary'), { recursive: true });
  const { shell, asked } = await session();
  await assert.rejects(shell('ls'), /permission\.rejected/);
  assert.match(asked[0].message, /boundary unavailable/);
});
