import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';
import { closeSync, openSync, readSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

/**
 * megai-rpc-hold (megai#1686): rpc hosts (T3 Code) only show work done inside a run. A
 * background acp_delegate run reports back through a later, self-started turn that the
 * host does not show, so the visible run looks finished while the work silently stops.
 *
 * In rpc mode (or MEGAI_RPC_HOLD=1; =0 turns it off) this extension:
 * - adds a short rule to the system prompt: wait for what you started inside the turn;
 * - tracks async acp_delegate runs started in the current run from their tool results
 *   (details.kind "delegate", details.runId, details.status);
 * - when the model tries to end the run while one of them still runs, continues the run
 *   with a visible message asking for acp_delegate_wait. Bounded: NUDGES_IN_A_ROW without
 *   progress on a pending run in between, NUDGES_MAX per run. TUI and print modes are unchanged;
 * - runs every acp_delegate in the background and bounds each acp_delegate_wait to WAIT_MS, so
 *   no single tool call holds the run (and the user's messages) for a whole delegate (megai#1819);
 * - at the end of each wait slice reads the delegate's own session/activity files: shows its last step, and when
 *   it made no progress past a stall budget, reports it stuck and drops it from the hold (megai#1821).
 */
export const CUSTOM_TYPE = 'megai-rpc-hold';
export const NUDGES_IN_A_ROW = 3;
export const NUDGES_MAX = 120; // 120 nudges of one 180 s wait slice = 6 h
// Only a terminal status ends a hold; any other or unknown status keeps the run pending.
const TERMINAL = new Set(['completed', 'failed', 'cancelled', 'timed out', 'timedout']);
const DELEGATE_TOOLS = new Set(['acp_delegate', 'acp_delegate_wait', 'acp_delegate_cancel']);
// Shapes from billion-context 0.1.217 (acp_delegate tools): details = makeResultMeta(run) =
// { kind: "delegate", agent, runId: "del_<base36>_<rand>", task, status }; the completion
// notice starts "[acp_delegate completed] **<agent>** (runId `<id>`" or "[acp_delegate FAILED".
const NOTICE = /\[acp_delegate (?:completed|FAILED|cancelled|timed out)[^\n]*?runId `?(del_[\w-]+)/gi;
// The per-run header of formatRunResult, also used by billion-context's recovery notice:
// "Delegate **<agent>** (runId `<id>`) completed (exit 0)".
const RESULT_HEADER = /Delegate \*\*[^*\n]+\*\* \(runId `(del_[\w-]+)`\) (?:completed|failed|cancelled|timed out)/gi;

// megai#1819 (replaces megai#1792's forced async:false): a blocking acp_delegate held the parent in ONE tool call
// for 10-80 min. Pi delivers steering messages only after the current tool calls finish, so the user's messages
// went unread, the run showed no progress, and Stop killed the sync child (SIGTERM, exit 143) and its work.
// Now every delegate runs async (a background child survives Stop), and the run waits for it in bounded
// acp_delegate_wait slices: each slice returns within WAIT_MS, so queued user messages are read in between.
export const WAIT_MS = 180_000;
const WAIT_MIN_MS = 60_000;
const DELEGATE_RULE = `- acp_delegate here always runs in the background (async is forced) and returns its runId at once; launch independent delegates in ONE message, do any other work you have, then call acp_delegate_wait for each (several in one message run concurrently). A wait returns after at most ${WAIT_MS / 1000} s; while the run is still going call acp_delegate_wait again (the "do NOT retry" advice of that tool does not apply here) and answer any new user message first. Stop no longer kills a running delegate: after an interrupted turn, wait on its runId instead of starting it again (delegates cannot start delegates: megai-delegate-lane);`;
const WAIT_TIMEOUT_TEXT = (runId: string, last = '') => `Delegate \`${runId}\` is still running (this wait ended first; this host keeps the turn open until it finishes).${last ? ` ${last}` : ''} Handle any new user message or other ready work first, then call acp_delegate_wait({ runId: "${runId}" }) again. Do not end the turn and do not start it again.`;

// megai#1821: a hung delegate (dead model stream, stuck tool) must surface in minutes, not after 80 min of waits.
// billion-context 0.1.217 writes each delegate's entries to <tmpdir>/acp-delegate/<runId>.session.jsonl (appended at
// every message end) and tool steps to <runId>.activity. No write for longer than the budget of the step it is in
// means stuck. Budgets: a running tool gets its own timeout (bash takes seconds) plus TOOL_GRACE_MS, a tool with no
// timeout TOOL_NO_TIMEOUT_MS; waiting on the model MODEL_STALL_MS (216 earlier runs: longest healthy model gap 411 s,
// a 429 retry). MEGAI_DELEGATE_STALL_*_MS override them (tests, E2E).
export const DELEGATE_DIR = join(tmpdir(), 'acp-delegate');
const envMs = (name: string, def: number) => { const v = Number(process.env[name]); return Number.isFinite(v) && v > 0 ? v : def; };
export const MODEL_STALL_MS = envMs('MEGAI_DELEGATE_STALL_MODEL_MS', 10 * 60_000);
export const TOOL_GRACE_MS = envMs('MEGAI_DELEGATE_STALL_GRACE_MS', 2 * 60_000);
export const TOOL_NO_TIMEOUT_MS = envMs('MEGAI_DELEGATE_STALL_TOOL_MS', 30 * 60_000);
const TAIL_BYTES = 256 * 1024;

export type Progress = { idleMs: number; budgetMs: number; step: string; stuck: boolean };

function mtimeMs(path: string): number { try { return statSync(path).mtimeMs; } catch { return 0; } }

function tail(path: string, bytes = TAIL_BYTES): string {
  let fd: number | undefined;
  try {
    fd = openSync(path, 'r');
    const size = statSync(path).size;
    const len = Math.min(size, bytes);
    const buf = Buffer.alloc(len);
    readSync(fd, buf, 0, len, size - len);
    return buf.toString('utf8');
  } catch { return ''; } finally { if (fd !== undefined) try { closeSync(fd); } catch { /* ignore */ } }
}

const short = (s: string, n = 120) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

/** Where a delegate is from its files: running tool calls of its last assistant message, or waiting on the model. Undefined when unreadable (fail open). */
export function delegateProgress(runId: string, now = Date.now(), dir = DELEGATE_DIR): Progress | undefined {
  if (!/^del_[\w-]+$/.test(runId)) return undefined;
  const session = join(dir, `${runId}.session.jsonl`);
  const last = Math.max(mtimeMs(session), mtimeMs(join(dir, `${runId}.activity`)));
  if (!last) return undefined;
  if (tail(join(dir, `${runId}.out`), 64).trim()) return undefined; // finished (result or partial output written): not a stall
  const entries: any[] = [];
  for (const line of tail(session).split('\n')) {
    if (!line.startsWith('{')) continue; // the first line of a tail slice may be cut
    try { entries.push(JSON.parse(line)); } catch { /* cut or partial line */ }
  }
  const msgs = entries.filter((e) => e?.type === 'message' && e.message).map((e) => e.message);
  let ai = -1;
  for (let i = msgs.length - 1; i >= 0; i--) if (msgs[i].role === 'assistant') { ai = i; break; }
  const done = new Set(msgs.slice(ai + 1).filter((m) => m.role === 'toolResult').map((m) => m.toolCallId));
  const calls = ai < 0 ? [] : (Array.isArray(msgs[ai].content) ? msgs[ai].content : [])
    .filter((c: any) => c?.type === 'toolCall' && !done.has(c.id));
  let budgetMs = MODEL_STALL_MS;
  let step = 'waiting on the model';
  if (calls.length) {
    const timeouts = calls.map((c: any) => Number(c.arguments?.timeout));
    budgetMs = timeouts.every((t: number) => Number.isFinite(t) && t > 0)
      ? Math.max(...timeouts) * 1000 + TOOL_GRACE_MS : TOOL_NO_TIMEOUT_MS;
    step = `running ${calls.map((c: any) => short(`${c.name} ${typeof c.arguments?.command === 'string' ? c.arguments.command : ''}`.trim(), 80)).join(', ')}`;
  }
  const idleMs = Math.max(0, now - last);
  return { idleMs, budgetMs, step, stuck: idleMs > budgetMs };
}

const mins = (ms: number) => `${Math.round(ms / 6000) / 10} min`;
const STUCK_TEXT = (runId: string, agent: string, p: Progress) => `Delegate \`${runId}\` looks STUCK: no progress for ${mins(p.idleMs)} (budget ${mins(p.budgetMs)}; last step: ${p.step}). It no longer holds this turn. Do not wait on it again: call acp_delegate_cancel({ runId: "${runId}" }), then resume it ONCE with acp_delegate({ agent: "${agent}", resumeFrom: "${runId}" }) and wait on the new run; if that one gets stuck too, or the work can be finished directly, do it yourself or tell the user it hung and what it had done (read ${join(DELEGATE_DIR, `${runId}.session.jsonl`)} for its progress).`;

/** In a held (rpc) session, make an acp_delegate call run in the background. Returns true when it changed the input. */
export function forceAsync(event: any): boolean {
  if (event?.toolName !== 'acp_delegate' || !event.input || typeof event.input !== 'object') return false;
  if (event.input.async === true) return false;
  event.input.async = true;
  return true;
}

/** acp_delegate_wait takes ms (values below 1000 are seconds); a missing or short timeout becomes one WAIT_MS slice. */
export function boundWait(event: any): boolean {
  if (event?.toolName !== 'acp_delegate_wait' || !event.input || typeof event.input !== 'object') return false;
  const t = Number(event.input.timeout);
  const ms = Number.isFinite(t) && t > 0 ? (t < 1000 ? t * 1000 : t) : 0;
  if (ms >= WAIT_MIN_MS && ms <= WAIT_MS) return false;
  event.input.timeout = WAIT_MS;
  return true;
}

/**
 * A wait slice that ended with the run still going: replace "do NOT keep waiting" with "wait again" plus its last
 * step, or, when the run made no progress past its stall budget, with "stuck: cancel and resume once" (stuck: true).
 */
export function waitTimeoutPatch(event: any, now = Date.now(), dir = DELEGATE_DIR): { content: { type: 'text'; text: string }[]; stuck?: boolean } | undefined {
  if (event?.toolName !== 'acp_delegate_wait' || event?.isError) return undefined;
  const d = event?.details;
  if (d?.kind !== 'delegate' || typeof d.runId !== 'string') return undefined;
  if (TERMINAL.has(String(d.status ?? '').toLowerCase())) return undefined;
  if (!/still running|timed out/i.test(textOf(event.content))) return undefined;
  let p: Progress | undefined;
  try { p = delegateProgress(d.runId, now, dir); } catch { p = undefined; }
  if (p?.stuck) return { content: [{ type: 'text', text: STUCK_TEXT(d.runId, String(d.agent ?? 'worker'), p) }], stuck: true };
  const last = p ? `Last progress ${mins(p.idleMs)} ago; now ${p.step}.` : '';
  return { content: [{ type: 'text', text: WAIT_TIMEOUT_TEXT(d.runId, last) }] };
}

/** Shortest wait slice when it is cut to a delegate's remaining stall budget. */
export const SLICE_MIN_MS = 30_000;

/**
 * Before an acp_delegate_wait (megai#1821): a run that is already stuck is not waited on again (the call is blocked
 * with the stuck report, so the model cancels it); a live run's slice ends shortly after its stall budget would run
 * out, so a hang surfaces within about SLICE_MIN_MS of its budget instead of up to a whole WAIT_MS later.
 */
export function stallGate(event: any, agent = 'worker', now = Date.now(), dir = DELEGATE_DIR): { stuck?: string; block?: { block: true; reason: string } } | undefined {
  if (event?.toolName !== 'acp_delegate_wait' || !event.input || typeof event.input !== 'object') return undefined;
  const runId = event.input.runId;
  if (typeof runId !== 'string') return undefined;
  let p: Progress | undefined;
  try { p = delegateProgress(runId, now, dir); } catch { return undefined; }
  if (!p) return undefined;
  if (p.stuck) return { stuck: runId, block: { block: true, reason: STUCK_TEXT(runId, agent, p) } };
  const raw = Number(event.input.timeout);
  const t = Number.isFinite(raw) && raw > 0 && raw < 1000 ? raw * 1000 : raw; // below 1000 means seconds
  const left = Math.max(SLICE_MIN_MS, p.budgetMs - p.idleMs + 10_000);
  if (Number.isFinite(t) && t > left) event.input.timeout = left;
  return {};
}

/** The rpc_host prompt section; the delegate line only when the acp_delegate tool is active. */
export function holdRule(tools: unknown): string {
  const delegates = !Array.isArray(tools) || tools.includes('acp_delegate');
  return [
    'This host shows only work done inside the current run; a turn started later by a notification is invisible to the user.',
    'So never end the turn while work you started for this request is still running:',
    ...(delegates ? [DELEGATE_RULE] : []),
    '- a busy shared lock or slot: wait inside the turn (heavy jobs: megai-task-resources slot -t <seconds> -- CMD; tool timeout above wait plus run) instead of ending the turn with "queued";',
    'End the turn only with the finished result, a reserved blocker, or a long-lived server you say you left running.',
  ].join('\n');
}

export function holdFromEnv(mode: string | undefined, env: NodeJS.ProcessEnv = process.env): boolean {
  const v = String(env.MEGAI_RPC_HOLD ?? '').trim();
  if (v === '1') return true;
  if (v === '0') return false;
  return mode === 'rpc';
}

function textOf(content: unknown): string {
  if (typeof content === 'string') return content;
  if (!Array.isArray(content)) return '';
  return content.filter((c: any) => c?.type === 'text' && typeof c.text === 'string').map((c: any) => c.text).join('\n');
}

export type Pending = Map<string, string>;

/**
 * Update the pending set from one tool result. Returns true only when a run of this request
 * was started, updated or ended (progress that resets the in-row nudge budget); an error, a
 * result without a runId or a wait on a run from an earlier request is not progress.
 */
export function trackToolResult(pending: Pending, event: any): boolean {
  const tool = String(event?.toolName ?? '');
  if (!DELEGATE_TOOLS.has(tool) || event?.isError) return false;
  const d = event?.details;
  if (d?.kind !== 'delegate' || typeof d.runId !== 'string') return false;
  if (TERMINAL.has(String(d.status ?? '').toLowerCase())) return pending.delete(d.runId);
  if (pending.has(d.runId)) return true; // still running (e.g. a wait timeout)
  // A new async launch joins the hold, and so does a still-running run of an earlier request
  // (e.g. one that survived Stop) once this request waits on it (megai#1819). A sync call
  // (async:false) returns after the run ended; a cancel on an unknown id is not a hold.
  if (tool === 'acp_delegate_cancel' || (tool === 'acp_delegate' && event.input?.async === false)) return false;
  pending.set(d.runId, String(d.agent ?? 'delegate'));
  return true;
}

/** Completion notifications injected into the chat end a pending run too. */
export function trackMessage(pending: Pending, message: any): void {
  if (!pending.size || !message || message.role === 'assistant') return;
  const text = textOf(message.content);
  for (const m of text.matchAll(NOTICE)) pending.delete(m[1]);
  for (const m of text.matchAll(RESULT_HEADER)) pending.delete(m[1]);
}

export function buildNudge(pending: Pending, round: number): string {
  const list = [...pending].map(([id, agent]) => `\`${id}\` (${agent})`).join(', ');
  return [
    `[megai rpc-hold ${round}] ${pending.size} background delegate run(s) you started are still running: ${list}.`,
    'This host shows only the current run, so do not end the turn yet.',
    `Call acp_delegate_wait({ runId, timeout: ${WAIT_MS} }) for each (again while it is still running), then finish the task with their results.`,
    'Cancel a run with acp_delegate_cancel only if it is no longer needed.',
  ].join(' ');
}

export default function (pi: ExtensionAPI) {
  let hold = false;
  const pending: Pending = new Map();
  let inRow = 0;
  let total = 0;
  const reset = () => { pending.clear(); inRow = 0; total = 0; };

  pi.on('session_start', async (_event: any, ctx: any) => {
    hold = holdFromEnv(ctx?.mode);
    reset();
  });

  // Edits sections in place; returning systemPrompt would freeze the prompt (pi-config/CHECKS.md).
  // When another extension already forced the prompt, sections are no longer rendered, so the
  // rule is appended to the forced prompt instead.
  pi.on('before_agent_start', async (event: any) => {
    if (!hold || !event) return;
    const opts = (event.systemPromptOptions ??= {});
    const rule = holdRule(opts.selectedTools);
    if (opts.forceSystemPrompt !== undefined) return { systemPrompt: `${event.systemPrompt ?? ''}\n\n<rpc_host>\n${rule}\n</rpc_host>` };
    const sections = (opts.sections ??= {});
    sections.rpc_host = rule;
  });

  pi.on('tool_call', async (event: any) => {
    if (!hold) return;
    forceAsync(event);
    boundWait(event);
    const gate = stallGate(event, pending.get(event?.input?.runId));
    if (gate?.stuck) pending.delete(gate.stuck); // a blocked call gets no tool_result
    return gate?.block;
  });

  pi.on('tool_result', async (event: any) => {
    if (!hold) return;
    if (trackToolResult(pending, event)) inRow = 0;
    const patch = waitTimeoutPatch(event);
    if (!patch) return;
    if (patch.stuck) pending.delete(event.details.runId); // a stuck run must not keep the turn open
    return { content: patch.content };
  });

  pi.on('message_end', async (event: any) => {
    if (hold) trackMessage(pending, event?.message);
  });

  pi.on('agent_before_settle', async (event: any, ctx: any) => {
    try {
      if (!hold || !pending.size || (event?.outcome && event.outcome !== 'completed')) return;
      if (event?.continue || ctx?.hasPendingMessages?.() || (event?.context?.pendingMessages?.length ?? 0) > 0) return;
      if (inRow >= NUDGES_IN_A_ROW || total >= NUDGES_MAX) return;
      inRow++;
      total++;
      return {
        entries: [...(event?.entries ?? []), {
          type: 'custom_message', customType: CUSTOM_TYPE, display: true,
          content: buildNudge(pending, total), details: { runs: [...pending.keys()], round: total },
        }],
        continue: true,
      };
    } catch {
      return; // fail open: never break settlement
    }
  });

  // Only runs started for the current request hold a run.
  pi.on('agent_settled', async () => reset());
}
