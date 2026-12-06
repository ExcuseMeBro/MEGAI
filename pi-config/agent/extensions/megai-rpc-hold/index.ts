import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';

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
 *   progress on a pending run in between, NUDGES_MAX per run. TUI and print modes are unchanged.
 */
export const CUSTOM_TYPE = 'megai-rpc-hold';
export const NUDGES_IN_A_ROW = 3;
export const NUDGES_MAX = 120; // 120 waits of 300 s = 10 h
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

// megai#1792: async delegates made the model loop on acp_delegate_wait (capped at 300 s per call) for hours.
// Here every acp_delegate call runs blocking (async:false is forced in tool_call): one call returns the result,
// and several calls in one message run concurrently (Pi executes sibling tool calls in parallel).
const DELEGATE_RULE = '- acp_delegate here always blocks until the delegate finishes and returns its result (async:false is forced): for parallel work put all acp_delegate calls in ONE message, they run concurrently; never loop on acp_delegate_wait; the batch returns only when its slowest delegate ends, so a quick delegate whose result unblocks other work gets its own earlier call, and each task names its focused test scope (delegates cannot start delegates: megai-delegate-lane);';

/** In a held (rpc) session, make an acp_delegate call blocking. Returns true when it changed the input. */
export function forceSync(event: any): boolean {
  if (event?.toolName !== 'acp_delegate' || !event.input || typeof event.input !== 'object') return false;
  if (event.input.async === false) return false;
  event.input.async = false;
  return true;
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
  // Only a new async launch joins the hold; a sync call (async:false) returns after the
  // run ended, and a wait/cancel on an unknown id belongs to an earlier request.
  if (tool !== 'acp_delegate' || event.input?.async === false) return false;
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
    'Call acp_delegate_wait({ runId, timeout: 300000 }) for each (again after a wait timeout), then finish the task with their results.',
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
    if (hold) forceSync(event);
  });

  pi.on('tool_result', async (event: any) => {
    if (hold && trackToolResult(pending, event)) inRow = 0;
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
