import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';

/**
 * megai-delegate-lane (megai#1818): an acp_delegate child is one lane of its parent's
 * batch, and the parent's forced-sync batch returns only when the slowest lane ends.
 * Measured lane time (2026-12-05..07, 79 runs) went to nested reviewer delegates
 * (5-7.6 min each, with resumes), sleep polling (760 s in one lane) and the full E2E
 * suite rerun 5-6 times after single failures; spawn overhead was 0.55 s.
 *
 * Active only in a delegated child (billion-context sets PI_ACP_DELEGATE_DEPTH >= 1 on
 * the child process; MEGAI_DELEGATE_LANE=0 turns it off, =1 forces it on). It:
 * - adds a <delegate_lane> prompt section with the lane rules;
 * - blocks acp_delegate / acp_delegate_wait in the child (the parent owns parallelism and
 *   review; a lane does its own work);
 * - blocks bash sleep polling: sleeps adding up to SLEEP_MAX s or more, or a while/until/for loop
 *   that sleeps LOOP_SLEEP_MAX s or more per round.
 */
export const SLEEP_MAX = 30;
export const LOOP_SLEEP_MAX = 5;
const DELEGATE_TOOLS = new Set(['acp_delegate', 'acp_delegate_wait']);

export const LANE_RULE = [
  'You are a delegated lane: your parent waits for you, and its whole parallel batch returns only when the slowest lane ends. Finish your task in the least wall time:',
  '- do the work yourself: no acp_delegate or other subagents (blocked here); a review the task asks for is your own self-review plus the diff-security skill, and megai-change-review only for a risk-area change you deliver yourself;',
  '- tests: after a failure rerun only the failing tests (one file, --grep, -k or -run) until they pass; run the full required suite ONCE on the final candidate, and use worker run --once --ref <SHA> for a gate that already passed on that commit;',
  '- wait for a job in one foreground call with a bounded timeout (worker run, worker wait <JOB>, megai-task-resources slot -t <s> -- CMD), never a sleep/poll loop (blocked here) or repeated worker logs / status checks;',
  '- end with a short report: what changed, SHA or files, test commands with results, anything not done and why.',
].join('\n');

export function laneFromEnv(env: NodeJS.ProcessEnv = process.env): boolean {
  const v = String(env.MEGAI_DELEGATE_LANE ?? '').trim();
  if (v === '1') return true;
  if (v === '0') return false;
  const depth = Number(env.PI_ACP_DELEGATE_DEPTH ?? '0');
  return Number.isFinite(depth) && depth >= 1;
}

const UNIT: Record<string, number> = { '': 1, s: 1, m: 60, h: 3600, d: 86400 };

/** Seconds of every `sleep` argument in a shell command (`sleep 1m 30`, `sleep 0.5`). */
function sleeps(cmd: string): { at: number; seconds: number }[] {
  const out: { at: number; seconds: number }[] = [];
  for (const m of cmd.matchAll(/(^|[\s;&|(`{]|\bdo\b|\bthen\b)sleep((?:\s+\d+(?:\.\d+)?[smhd]?)+)(?=$|[\s;&|)`}])/g)) {
    let seconds = 0;
    for (const a of m[2].trim().split(/\s+/)) {
      const p = /^(\d+(?:\.\d+)?)([smhd]?)$/.exec(a);
      if (p) seconds += Number(p[1]) * UNIT[p[2]];
    }
    out.push({ at: (m.index ?? 0) + m[1].length, seconds });
  }
  return out;
}

/** Why a bash command is sleep polling, or null. */
export function sleepPoll(cmd: unknown): string | null {
  if (typeof cmd !== 'string' || !cmd.includes('sleep')) return null;
  const list = sleeps(cmd);
  const total = list.reduce((n, s) => n + s.seconds, 0);
  if (total >= SLEEP_MAX) return `sleep ${total} s`;
  for (const s of list) {
    if (s.seconds < LOOP_SLEEP_MAX) continue;
    const before = cmd.slice(0, s.at);
    // do/done count only in command position (after ; newline & | ( or another keyword), not as arguments (grep -q done).
    const words = [...before.matchAll(/(?:^|[;\n&|(]|\b(?:do|then|else))\s*(do|done)(?=$|[\s;&|)])/g)].map((m) => m[1]);
    const opened = words.filter((w) => w === 'do').length - words.filter((w) => w === 'done').length;
    if (opened > 0 && /\b(?:while|until|for)\b/.test(before)) {
      return `a loop that sleeps ${s.seconds} s per round`;
    }
  }
  return null;
}

export function laneBlock(event: any): { block: true; reason: string } | undefined {
  const tool = String(event?.toolName ?? '');
  if (DELEGATE_TOOLS.has(tool)) {
    return { block: true, reason: `${tool} is off in a delegated lane: do this work yourself in this session (your parent runs the lanes in parallel and owns their review).` };
  }
  if (tool === 'bash') {
    const why = sleepPoll(event?.input?.command);
    if (why) {
      return { block: true, reason: `Sleep polling blocked in a delegated lane (${why}): your parent waits for you. Wait in ONE foreground call with a bounded timeout instead: worker run …, worker wait <JOB>, megai-task-resources slot -t <s> -- CMD, or the command itself (curl --retry, a test runner).` };
    }
  }
  return undefined;
}

export default function (pi: ExtensionAPI) {
  const lane = laneFromEnv();
  if (!lane) return;

  // Edits sections in place; returning systemPrompt would freeze the prompt (pi-config/CHECKS.md).
  pi.on('before_agent_start', async (event: any) => {
    if (!event) return;
    const opts = (event.systemPromptOptions ??= {});
    if (opts.forceSystemPrompt !== undefined) return { systemPrompt: `${event.systemPrompt ?? ''}\n\n<delegate_lane>\n${LANE_RULE}\n</delegate_lane>` };
    (opts.sections ??= {}).delegate_lane = LANE_RULE;
  });

  pi.on('tool_call', async (event: any) => laneBlock(event));
}
