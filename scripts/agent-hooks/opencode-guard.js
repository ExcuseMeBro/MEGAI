// MEGAI guard for OpenCode (v2 plugin): Pi's megai-action-boundary and megai-test-guard,
// imported live, so OpenCode classifies a shell command like Pi, Claude and Codex do.
// Installed by scripts/install_agent_sync.py as ~/.config/opencode/plugins/megai-guard.js.
//
// The check runs in `execute.before` on the whole command: OpenCode's own shell permission
// request splits it into parts and drops some (`cd …`). A reserved action asks through a
// permission request marked `megaiGuard`, which the `evaluate` hook turns into "ask" even
// where the session allows everything (T3 Code full access). Unlike Pi and Claude there is
// no "the user asked for this push" exception: in a subagent the "user" is another agent.
import { statSync } from 'node:fs';
import { homedir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const MARK = 'megaiGuard';
const BROKAN_DESTRUCTIVE = /^brokan_(delete_(?:task|project))$/;

// The background service lives for weeks: the mtime reloads rules that changed under it.
async function load(extension, file) {
  const path = join(homedir(), '.pi/agent/extensions', extension, file);
  return import(`${pathToFileURL(path).href}?v=${statSync(path).mtimeMs}`);
}

// What the action boundary says about this call: null to let it through, else
// { category, block } where block is the refusal text for calls no approval can allow.
async function judge(toolName, input) {
  try {
    const boundary = await load('megai-action-boundary', 'boundary.mjs');
    const verdict = boundary.classify({ toolName, input });
    if (verdict.risk === 'approval') return { category: verdict.category };
    if (verdict.risk !== 'block') return null;
    const why = verdict.category !== 'session-stop'
      ? boundary.blockReason(verdict.category)
      : 'broad process stop blocked (pkill/killall/launchctl/systemctl can stop every session, including this one). Stop only the exact blocking process with `kill <PID>`; do not retry this call.';
    return { category: verdict.category, block: `MEGAI action boundary: ${why}` };
  } catch {
    // Never waved through unchecked: the user decides.
    return { category: 'boundary-unavailable' };
  }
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
    await ctx.permission.hook('evaluate', (event) => {
      const category = event.metadata?.[MARK];
      if (!category || event.effect === 'deny') return;
      event.effect = 'ask';
      event.message = category === 'boundary-unavailable'
        ? 'MEGAI action boundary unavailable; this call is not checked. Approve only if you asked for exactly this.'
        : `MEGAI action boundary: ${category} needs explicit user approval. Approve only if you asked for exactly this.`;
    });

    await ctx.tool.hook('execute.before', async (event) => {
      const brokan = BROKAN_DESTRUCTIVE.exec(event.tool);
      const command = event.tool === 'shell' ? event.input?.command : undefined;
      if (!brokan && typeof command !== 'string') return;

      const verdict = brokan
        ? await judge(`mcp__brokan__${brokan[1]}`, event.input ?? {})
        : await judge('bash', { command });
      if (verdict?.block) throw new Error(verdict.block);

      if (command !== undefined) {
        const reason = await testGuard(command, resolve(ctx.location.directory, event.input.workdir ?? '.'));
        if (reason) throw new Error(reason);
      }

      // Rejecting (or a client that cannot ask) throws here, so the tool never runs.
      if (verdict) {
        await ctx.permission.assert({
          sessionID: event.sessionID,
          agent: event.agent,
          source: { type: 'tool', messageID: event.messageID, id: event.id },
          action: brokan ? event.tool : 'shell',
          resources: [command ?? event.tool],
          metadata: { [MARK]: verdict.category },
        });
      }
    });
  },
};
