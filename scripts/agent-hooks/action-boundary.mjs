#!/usr/bin/env node
// PreToolUse adapter for Claude Code and Codex around Pi's megai-action-boundary.
// The rules live in one place: ~/.pi/agent/extensions/megai-action-boundary/boundary.mjs,
// imported live, so Pi, Claude and Codex classify the same shell command the same way
// (deny wins, then ask, then allow; standing-approved dev delivery passes silently).
//
//   node action-boundary.mjs                 # Claude: approval -> "ask", block -> "deny"
//   node action-boundary.mjs --agent codex   # Codex has no "ask": approval and block -> "deny"
//
// Normal calls print nothing (the agent's own permission mode decides). When the boundary
// cannot be loaded or throws, a shell or Brokan-destructive call is not waved through:
// Claude asks, Codex denies. Unparseable hook input carries no tool to judge and passes.
import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const agent = process.argv.includes('--agent') ? process.argv[process.argv.indexOf('--agent') + 1] : 'claude';
const BOUNDARY = join(homedir(), '.pi/agent/extensions/megai-action-boundary/boundary.mjs');
const BROKAN_DESTRUCTIVE = /^mcp__brokan__(?:delete_task|delete_project)$/;
const SHELLS = /^(?:\/(?:usr\/)?bin\/)?(?:ba|z|da|k)?sh$/;

// A shell command from the hook input, or null when the tool runs none.
// Codex passes argv arrays like ["bash", "-lc", "<script>"]: the script is the command.
function commandOf(input) {
  const t = input?.tool_input;
  if (typeof t !== 'object' || t === null) return null;
  for (const key of ['command', 'cmd', 'script']) {
    const v = t[key];
    if (typeof v === 'string') return v;
    if (Array.isArray(v) && v.every((x) => typeof x === 'string')) {
      if (v.length === 3 && SHELLS.test(v[0]) && /^-\w*c\w*$/.test(v[1])) return v[2];
      return v.join(' ');
    }
  }
  return null;
}

function eventOf(input) {
  const name = String(input?.tool_name ?? '');
  if (BROKAN_DESTRUCTIVE.test(name)) return { toolName: name, input: input.tool_input ?? {} };
  const command = commandOf(input);
  return command === null ? null : { toolName: 'bash', input: { command } };
}

function decide(decision, reason) {
  process.stdout.write(JSON.stringify({
    hookSpecificOutput: { hookEventName: 'PreToolUse', permissionDecision: decision, permissionDecisionReason: reason },
  }) + '\n');
  process.exit(0);
}

let input;
try {
  input = JSON.parse(readFileSync(0, 'utf8') || '{}');
} catch {
  process.exit(0);
}
const event = eventOf(input);
if (!event) process.exit(0);

let verdict;
let blockReason;
try {
  const boundary = await import(pathToFileURL(BOUNDARY).href);
  verdict = boundary.classify(event);
  blockReason = boundary.blockReason;
} catch (error) {
  const why = `MEGAI action boundary unavailable (${String(error?.code ?? error?.name ?? 'error')}); this call is not checked.`;
  if (agent === 'codex') decide('deny', `${why} Ask the user to run it, or reinstall Pi's megai-action-boundary.`);
  decide('ask', `${why} Approve only if you asked for exactly this.`);
}

if (verdict.risk === 'block') {
  if (verdict.category === 'heavy-lock' && typeof blockReason === 'function') decide('deny', `MEGAI action boundary: ${blockReason(verdict.category)}`);
  decide('deny', 'MEGAI action boundary: broad process stop blocked (pkill/killall/launchctl/systemctl can stop every session, including this one). Stop only the exact blocking process with `kill <PID>`; do not retry this call.');
}
if (verdict.risk === 'approval') {
  if (agent === 'codex') {
    decide('deny', `MEGAI action boundary: ${verdict.category} is reserved for explicit user approval (main/release/tag/force push, destructive git or rm, secret upload, sudo). Do not retry or work around it; ask the user to run it or approve it in a Pi or Claude session.`);
  }
  decide('ask', `MEGAI action boundary: ${verdict.category} needs explicit user approval. Approve only if you asked for exactly this.`);
}
process.exit(0);
