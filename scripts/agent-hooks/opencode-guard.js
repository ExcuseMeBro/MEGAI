// MEGAI guard for OpenCode (v2 plugin): Pi's megai-test-guard, imported live, so OpenCode
// refuses the same test-weakening push to dev as Pi, Claude and Codex do.
// Installed by scripts/install_agent_sync.py as ~/.config/opencode/plugins/megai-guard.js.
//
// The check runs in `execute.before` on the whole command: OpenCode's own shell permission
// request splits it into parts and drops some (`cd …`).
import { statSync } from 'node:fs';
import { homedir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

// The background service lives for weeks: the mtime reloads rules that changed under it.
async function load(extension, file) {
  const path = join(homedir(), '.pi/agent/extensions', extension, file);
  return import(`${pathToFileURL(path).href}?v=${statSync(path).mtimeMs}`);
}

// Refusal text for a push to dev that weakens tests or breaks the diff budget. Fails open.
async function testGuard(command, cwd) {
  if (!/\bpush\b/.test(command)) return '';
  try {
    const guard = await load('megai-test-guard', 'guard.mjs');
    if (!guard.guardEnabled()) return '';
    const pushes = guard.findDevPushes(command, cwd);
    const findings = pushes.flatMap(guard.checkPush);
    if (findings.length) return guard.blockReason(findings);
    const limit = guard.diffLimit();
    const oversize = limit ? pushes.flatMap((push) => guard.checkSize(push, limit)) : [];
    return oversize.length ? guard.sizeReason(oversize) : '';
  } catch {
    return '';
  }
}

export default {
  id: 'megai-guard',
  async setup(ctx) {
    await ctx.tool.hook('execute.before', async (event) => {
      const command = event.tool === 'shell' ? event.input?.command : undefined;
      if (typeof command !== 'string') return;
      const reason = await testGuard(command, resolve(ctx.location.directory, event.input.workdir ?? '.'));
      if (reason) throw new Error(reason);
    });
  },
};
