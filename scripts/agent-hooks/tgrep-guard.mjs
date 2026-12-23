#!/usr/bin/env node
// PreToolUse adapter: tgrep is the default search, as in Pi. Synced to Codex only (megai#2621).
// The rule lives in Pi's ~/.pi/agent/extensions/tgrep/search-policy.mjs (guardTgrepFirst),
// imported live, so the three agents classify the same search the same way.
//
//   node tgrep-guard.mjs                 # Claude: Bash, and the native Grep/Glob tools
//   node tgrep-guard.mjs --agent codex   # Codex: its shell tool (argv or string command)
//
// A turned-away call gets "deny" with the exact tgrep command to use instead; every other
// call prints nothing. Search is not a safety boundary, so a missing or broken policy, or
// unparseable hook input, passes silently rather than blocking the shell.
import { accessSync, constants, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { delimiter, join } from 'node:path';
import { pathToFileURL } from 'node:url';

const POLICY = join(homedir(), '.pi/agent/extensions/tgrep/search-policy.mjs');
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
  if (name === 'Grep' || name === 'Glob') return { toolName: name, input: input.tool_input ?? {} };
  const command = commandOf(input);
  return command === null ? null : { toolName: 'bash', input: { command } };
}

function tgrepAvailable() {
  const dirs = [...(process.env.PATH ?? '').split(delimiter), join(homedir(), '.local/bin')];
  return dirs.filter(Boolean).some((dir) => {
    try { accessSync(join(dir, 'tgrep'), constants.X_OK); return true; } catch { return false; }
  });
}

let input;
try {
  input = JSON.parse(readFileSync(0, 'utf8') || '{}');
} catch {
  process.exit(0);
}
const event = eventOf(input);
if (!event) process.exit(0);

let decision;
try {
  const policy = await import(pathToFileURL(POLICY).href);
  if (typeof policy.guardTgrepFirst !== 'function') process.exit(0);
  decision = policy.guardTgrepFirst(event, { tgrepAvailable: tgrepAvailable() });
} catch {
  process.exit(0);
}
if (decision?.block) {
  process.stdout.write(JSON.stringify({
    hookSpecificOutput: { hookEventName: 'PreToolUse', permissionDecision: 'deny', permissionDecisionReason: `MEGAI tgrep: ${decision.reason}` },
  }) + '\n');
}
process.exit(0);
