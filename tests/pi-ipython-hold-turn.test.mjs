import test from 'node:test';
import assert from 'node:assert/strict';
import { cpSync, existsSync, mkdirSync, mkdtempSync, rmSync, symlinkSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { piPackageRoot } from './pi-package.mjs';

// megai#1686: in rpc hosts (T3 Code) the ipython extension keeps bash() jobs inside the visible run.
const EXT = fileURLToPath(new URL('../pi-config/agent/extensions/ipython', import.meta.url));
const KERNEL = process.env.PI_IPYTHON_PYTHON ?? join(homedir(), '.pi/agent/uh-kernel/venv/bin/python');
const root = piPackageRoot?.() ?? process.env.PI_PACKAGE_ROOT;
const typebox = [root && join(root, 'node_modules/typebox'), root && join(dirname(root), '../typebox'), root && join(dirname(root), 'typebox')]
  .find((p) => p && existsSync(join(p, 'package.json')));
const skip = !existsSync(KERNEL) ? `no ipython kernel at ${KERNEL}` : !typebox ? 'typebox not found beside the Pi package' : false;

async function load(dir, mode) {
  const mod = await import(`${pathToFileURL(join(dir, 'ext/index.ts')).href}?mode=${mode}`);
  const h = {};
  let tool;
  mod.default({ on: (e, f) => (h[e] = f), registerTool: (t) => (tool = t), getActiveTools: () => ['ipython'], sendMessage: () => {} });
  const ctx = { mode, cwd: dir, isIdle: () => false, hasUI: false };
  await h.session_start({}, ctx);
  const opts = { sections: {}, selectedTools: ['ipython'] };
  await h.before_agent_start({ systemPromptOptions: opts, systemPrompt: '' }, ctx);
  return { h, tool, ctx, prompt: opts.sections.unharnessed };
}

test('ipython: rpc holds running bash() jobs in the run; tui unchanged', { skip, timeout: 60000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'ipy-hold-'));
  const sessions = [];
  try {
    cpSync(EXT, join(dir, 'ext'), { recursive: true });
    mkdirSync(join(dir, 'node_modules'));
    symlinkSync(typebox, join(dir, 'node_modules/typebox'));
    for (const mode of ['rpc', 'tui']) {
      const s = await load(dir, mode);
      sessions.push(s);
      const { h, tool, ctx, prompt } = s;
      if (mode === 'rpc') {
        assert.match(prompt, /Never end the turn while a `bash\(\)` job still runs/);
        assert.doesNotMatch(prompt, /end the turn and wait for the notification/);
      } else {
        assert.match(prompt, /end the turn and wait for the notification/);
      }
      await tool.execute('t1', { code: "h = bash('sleep 3')\nprint('started')" }, undefined, undefined, ctx);
      const settles = [];
      for (let i = 0; i < 4; i++) settles.push(await h.agent_before_settle({ entries: [] }, ctx));
      if (mode === 'rpc') {
        for (const r of settles.slice(0, 3)) {
          assert.equal(r?.continue, true);
          assert.equal(r.entries[0].customType, 'async_bash_running');
          assert.equal(r.entries[0].display, true);
        }
        assert.equal(settles[3], undefined, 'nudges are capped per run');
        await h.agent_settled({ aborted: false }, ctx);
        assert.equal((await h.agent_before_settle({ entries: [] }, ctx))?.continue, true, 'cap resets after the run settles');
      } else {
        assert.deepEqual(settles, [undefined, undefined, undefined, undefined]);
      }
      await tool.execute('t2', { code: 'await h' }, undefined, undefined, ctx);
      let after;
      for (let i = 0; i < 30; i++) {
        await h.agent_settled({ aborted: false }, ctx);
        after = await h.agent_before_settle({ entries: [] }, ctx);
        if (after?.entries?.[0]?.customType !== 'async_bash_running') break;
        await new Promise((r) => setTimeout(r, 100)); // the job's end activity arrives asynchronously
      }
      assert.ok(after === undefined || after.entries[0].customType === 'async_bash_completion', 'no hold once the job ended');
    }
  } finally {
    for (const s of sessions) await s.h.session_shutdown({}, s.ctx).catch(() => {});
    rmSync(dir, { recursive: true, force: true });
  }
});
