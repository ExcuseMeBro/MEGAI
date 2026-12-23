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
import { closeSync, fstatSync, openSync, readFileSync, readSync } from 'node:fs';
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

// The user's latest own prompt in a Claude transcript (megai#2491): a protected push the
// user asked for there runs without a second prompt. Tool results, meta/compact entries,
// sidechains and subagent calls (their "user" is the parent agent) never count; the latest
// genuine user turn decides. Reads at
// most the last 8 MiB; an unreadable transcript just means no request (the prompt stays).
const TAIL_BYTES = 8 * 1024 * 1024;
function latestUserText(input) {
  // Codex transcripts are a different format with injected context: no request is read there.
  if (agent !== 'claude' || input?.agent_id || typeof input?.transcript_path !== 'string') return '';
  let fd;
  try {
    fd = openSync(input.transcript_path, 'r');
    const size = fstatSync(fd).size;
    const length = Math.min(size, TAIL_BYTES);
    const buf = Buffer.alloc(length);
    readSync(fd, buf, 0, length, size - length);
    const lines = buf.toString('utf8').split('\n');
    for (let i = lines.length - 1; i >= 0; i -= 1) {
      if (!lines[i].includes('"user"')) continue;
      let entry;
      // A corrupt record may be the latest turn: never fall back to an older request.
      try { entry = JSON.parse(lines[i]); } catch { return ''; }
      if (entry?.type !== 'user' || entry.isMeta || entry.isSidechain || entry.isCompactSummary) continue;
      const content = entry.message?.content;
      if (typeof content === 'string') return content;
      if (Array.isArray(content) && content.some((b) => b?.type === 'tool_result')) continue;
      // The latest genuine turn decides, even with no text (an image): never an older one.
      return Array.isArray(content) ? content.filter((b) => b?.type === 'text' && typeof b.text === 'string').map((b) => b.text).join('\n') : '';
    }
  } catch { /* no transcript: no request */ } finally { if (fd !== undefined) closeSync(fd); }
  return '';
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
  verdict = boundary.classify(event, { userText: event.toolName === 'bash' ? latestUserText(input) : '' });
  blockReason = boundary.blockReason;
} catch (error) {
  const why = `MEGAI action boundary unavailable (${String(error?.code ?? error?.name ?? 'error')}); this call is not checked.`;
  if (agent === 'codex') decide('deny', `${why} Ask the user to run it, or reinstall Pi's megai-action-boundary.`);
  decide('ask', `${why} Approve only if you asked for exactly this.`);
}

if (verdict.risk === 'block') {
  if (verdict.category !== 'session-stop' && typeof blockReason === 'function') decide('deny', `MEGAI action boundary: ${blockReason(verdict.category)}`);
  decide('deny', 'MEGAI action boundary: broad process stop blocked (pkill/killall/launchctl/systemctl can stop every session, including this one). Stop only the exact blocking process with `kill <PID>`; do not retry this call.');
}
if (verdict.risk === 'approval') {
  if (agent === 'codex') {
    decide('deny', `MEGAI action boundary: ${verdict.category} is reserved for explicit user approval (main/release/tag/force push, destructive git or rm, secret upload, sudo). Do not retry or work around it; ask the user to run it or approve it in a Pi or Claude session.`);
  }
  decide('ask', `MEGAI action boundary: ${verdict.category} needs explicit user approval. Approve only if you asked for exactly this.`);
}
process.exit(0);
