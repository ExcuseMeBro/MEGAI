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
 * - blocks bash sleep polling (see sleepPoll): long sleeps, open-ended while/until polls and
 *   counted for loops that sleep LOOP_BUDGET s or more; a short bounded poll passes;
 * - blocks the (SUITE_RUNS_MAX+1)th run of the same unfiltered test-suite command (direct or
 *   inside worker run) and the (POLLS_MAX+1)th worker logs/status/jobs poll of the same job.
 */
export const SLEEP_MAX = 30;
export const LOOP_SLEEP_MAX = 5;
export const SUITE_RUNS_MAX = 3; // same unfiltered suite command per lane: first run, after the fix, final
export const LOOP_BUDGET = 120; // seconds a counted for loop may sleep in total
export const POLLS_MAX = 3; // worker logs/status/jobs checks per job per lane
const DELEGATE_TOOLS = new Set(['acp_delegate', 'acp_delegate_wait']);

export const LANE_RULE = [
  'You are a delegated lane: your parent waits for you, and its whole parallel batch returns only when the slowest lane ends. Finish your task in the least wall time:',
  '- do the work yourself: no acp_delegate or other subagents (blocked here); a review the task asks for is your own self-review plus the diff-security skill, and megai-change-review only for a risk-area change you deliver yourself;',
  '- tests: after a failure rerun only the failing tests (one file, --grep, -k or -run) until they pass; run the full required suite ONCE on the final candidate, and use worker run --once --ref <SHA> for a gate that already passed on that commit (a 4th run of the same full suite is blocked here);',
  '- wait for a job in one foreground call with a bounded timeout (worker run, worker wait <JOB>, megai-task-resources slot -t <s> -- CMD), never a sleep/poll loop or more than 3 worker logs/status checks of one job (both blocked here);',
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

/** Every foreground `sleep` in a shell command with its seconds (`sleep 1m 30`); `sleep N &` (a heartbeat) is skipped. */
function sleeps(cmd: string): { at: number; seconds: number }[] {
  const out: { at: number; seconds: number }[] = [];
  for (const m of cmd.matchAll(/(^|[\s;&|(`{]|\bdo\b|\bthen\b)sleep((?:\s+\d+(?:\.\d+)?[smhd]?)+)(?=$|[\s;&|)`}])/g)) {
    const end = (m.index ?? 0) + m[0].length;
    if (/^\s*&(?!&)/.test(cmd.slice(end))) continue;
    let seconds = 0;
    for (const a of m[2].trim().split(/\s+/)) {
      const p = /^(\d+(?:\.\d+)?)([smhd]?)$/.exec(a);
      if (p) seconds += Number(p[1]) * UNIT[p[2]];
    }
    out.push({ at: (m.index ?? 0) + m[1].length, seconds });
  }
  return out;
}

/** The header of the innermost open while/until/for loop before `at`, or null when `at` is outside loops. */
function openLoop(cmd: string, at: number): string | null {
  const before = cmd.slice(0, at);
  // Keywords count only in command position, not as arguments (grep -q done).
  const kw = /(?:^|[;\n&|("'{]|\b(?:do|then|else))\s*(while|until|for|do|done)(?=$|[\s;&|)(])/g;
  const stack: string[] = [];
  let header = -1;
  for (const m of before.matchAll(kw)) {
    const w = m[1];
    const pos = (m.index ?? 0) + m[0].length - w.length;
    if (w === 'while' || w === 'until' || w === 'for') header = pos;
    else if (w === 'do') stack.push(header >= 0 ? before.slice(header, pos) : '');
    else stack.pop();
  }
  return stack.length ? stack[stack.length - 1] : null;
}

/** Rounds of a counted for loop (`for i in $(seq 1 N)`, `{1..N}`, `((i=0; i<N; …))`, literal words), or null. */
function rounds(header: string): number | null {
  let m = /^for\s+\w+\s+in\s+\$\(\s*seq\s+(?:(\d+)\s+)?(?:(\d+)\s+)?(\d+)\s*\)/.exec(header);
  if (m) { const first = Number(m[1] ?? 1); const step = m[2] ? Number(m[2]) : 1; return Math.max(0, Math.floor((Number(m[3]) - first) / (step || 1)) + 1); }
  m = /^for\s+\w+\s+in\s+\{(\d+)\.\.(\d+)\}/.exec(header);
  if (m) return Math.abs(Number(m[2]) - Number(m[1])) + 1;
  m = /^for\s*\(\(\s*\w+\s*=\s*(\d+)\s*;\s*\w+\s*(<=?)\s*(\d+)/.exec(header);
  if (m) return Math.max(0, Number(m[3]) - Number(m[1]) + (m[2] === '<=' ? 1 : 0));
  m = /^for\s+\w+\s+in\s+([^;\n]*?)\s*;?\s*$/.exec(header.trim());
  if (m && m[1] && !/[$*?`[{]/.test(m[1])) return m[1].split(/\s+/).length;
  return null;
}

/**
 * Why a bash command is sleep polling, or null. Blocked: foreground sleeps outside loops that
 * add up to SLEEP_MAX s; in a loop a round of SLEEP_MAX s, a while/until loop sleeping
 * LOOP_SLEEP_MAX s per round (no bound), or a counted for loop sleeping LOOP_BUDGET s in total.
 * A short bounded poll (7 rounds of 15 s for an external deploy) passes.
 */
export function sleepPoll(cmd: unknown): string | null {
  if (typeof cmd !== 'string' || !cmd.includes('sleep')) return null;
  let outside = 0;
  for (const s of sleeps(cmd)) {
    const loop = openLoop(cmd, s.at);
    if (loop === null) { outside += s.seconds; continue; }
    if (s.seconds >= SLEEP_MAX) return `a loop that sleeps ${s.seconds} s per round`;
    if (s.seconds < LOOP_SLEEP_MAX) continue;
    if (!loop.startsWith('for')) return `an open-ended ${loop.split(/\s/)[0]} loop that sleeps ${s.seconds} s per round`;
    const n = rounds(loop);
    if (n !== null && n * s.seconds >= LOOP_BUDGET) return `a loop of ${n} rounds × ${s.seconds} s`;
  }
  return outside >= SLEEP_MAX ? `sleep ${outside} s` : null;
}

// Heavy test runs: a known runner, or a test/e2e/ci/gate shell script; the match runs to the
// end of the shell segment (pipe, redirect, quote, ; or &&).
const RUNNER = /(?:\bnpx\s+)?(?:\bplaywright\s+test|\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:test|e2e)(?::[\w:-]+)?|\bpython3?\s+-m\s+(?:pytest|unittest)|\bpytest|\bgo\s+test|\bvitest|\bjest|\bcargo\s+(?:test|nextest)|\bgradlew\s+[\w:]*[tT]est\w*|\bmake\s+(?:test|e2e|check)\b|\b(?:bash|sh)\s+(?:-\w+\s+)*\S*(?:e2e|tests?|ci|gate)\S*\.sh)(?![\w.-])[^|;&<>\n'"]*/g;
// A run narrowed to some tests: a filter flag, a test file, a pytest node id or one Go package.
const FILTER = /(?:^|\s)(?:--grep|-g|-k|-run|--run|-t|--testNamePattern|--test-name-pattern|--last-failed|--lf|--only-failures|--onlyFailures)(?:[\s=]|$)|\S+\.(?:spec|test|e2e)\.[cm]?[jt]sx?\b|\S+_test\.go\b|\btest_\w+\.py\b|::|(?:^|\s)\.\/(?!\.\.\.)[\w./-]*\w(?=\s|$)/;

/**
 * Keys of the full (unfiltered) heavy suite runs in a shell command: runs shipped with
 * `worker run`, and Playwright/E2E runs anywhere. Cheap local unit reruns are not counted.
 * worker wait/logs attach to a run counted at launch; worker run --once replays a cached pass.
 */
export function suiteRuns(cmd: unknown): string[] {
  if (typeof cmd !== 'string' || /\bworker\s+(?:logs|wait|jobs|status|stop)\b|\bworker\s+run\b[^|;&\n]*\s--once\b/.test(cmd)) return [];
  const viaWorker = /\bworker\s+run\b/.test(cmd);
  const out: string[] = [];
  for (const m of cmd.matchAll(RUNNER)) {
    let run = m[0].replace(/\s+/g, ' ').trim();
    if (FILTER.test(` ${run}`)) continue;
    const script = /^(?:bash|sh)\s+(?:-\w+\s+)*(\S+)/.exec(run)?.[1];
    // Locally only E2E counts: a Playwright/e2e runner, or a script named for e2e, a worker, a gate or CI.
    const heavy = script ? /e2e|playwright|worker|gate|(?:^|[-_.])ci(?:[-_.]|$)/i.test(script.split('/').pop() ?? '') : /playwright|e2e/i.test(run);
    if (!viaWorker && !heavy) continue;
    // A script is the same suite from any directory: key it by its last two path parts.
    if (script) run = run.replace(script, script.split('/').slice(-2).join('/')).replace(/^sh\b/, 'bash');
    out.push(run);
  }
  return out;
}

/** Job keys of worker logs/status/jobs polls (a followed `worker logs JOB -f` is a wait, not a poll). */
export function workerPolls(cmd: unknown): string[] {
  if (typeof cmd !== 'string') return [];
  const out: string[] = [];
  for (const m of cmd.matchAll(/\bworker\s+(logs|status|jobs)\b([^|;&<>\n]*)/g)) {
    const args = m[2].trim().split(/\s+/).filter(Boolean);
    if (m[1] === 'logs' && args.some((a) => a === '-f' || a === '--follow')) continue;
    out.push(m[1] === 'logs' ? args.find((a) => !a.startsWith('-')) ?? 'logs' : m[1]);
  }
  return out;
}

export type Counts = Map<string, number>;

/** Why a lane may not run this tool call, or undefined. Counts allowed suite runs and worker polls. */
export function laneBlock(event: any, counts: Counts = new Map()): { block: true; reason: string } | undefined {
  const tool = String(event?.toolName ?? '');
  if (DELEGATE_TOOLS.has(tool)) {
    return { block: true, reason: `${tool} is off in a delegated lane: do this work yourself in this session (your parent runs the lanes in parallel and owns their review).` };
  }
  if (tool === 'bash') {
    const why = sleepPoll(event?.input?.command);
    if (why) {
      return { block: true, reason: `Sleep polling blocked in a delegated lane (${why}): your parent waits for you. Wait in ONE foreground call with a bounded timeout instead: worker run …, worker wait <JOB>, megai-task-resources slot -t <s> -- CMD, or the command itself (curl --retry, a test runner).` };
    }
    const suites = suiteRuns(event?.input?.command).map((k) => `suite:${k}`);
    const over = suites.find((k) => (counts.get(k) ?? 0) >= SUITE_RUNS_MAX);
    if (over) {
      return { block: true, reason: `Full-suite rerun blocked in a delegated lane: \`${over.slice(6)}\` already ran ${SUITE_RUNS_MAX} times. Rerun only the failing tests (a test file, --grep, -k, -run, --last-failed) until they pass; the passing full run you already have plus one final focused rerun is the evidence. Report it if the suite itself is broken.` };
    }
    const polls = workerPolls(event?.input?.command).map((k) => `poll:${k}`);
    const polled = polls.find((k) => (counts.get(k) ?? 0) >= POLLS_MAX);
    if (polled) {
      return { block: true, reason: `Repeated worker polling blocked in a delegated lane (${polled.slice(5)} checked ${POLLS_MAX} times): wait for a running job once with \`worker wait <JOB>\` (streams the output and exits with the job's code) in one call with a bounded timeout; for a finished job save its output once (\`worker logs <JOB> > /tmp/<job>.log\`) and read that file.` };
    }
    for (const k of [...suites, ...polls]) counts.set(k, (counts.get(k) ?? 0) + 1);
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

  const counts: Counts = new Map();
  pi.on('session_start', async () => counts.clear());
  pi.on('tool_call', async (event: any) => laneBlock(event, counts));
}
