import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';
import {
  CUSTOM_TYPE, buildNudge, classifyFinal, fingerprint, isGptModel, isQuestionPrompt, isReservedBlock, maxFromEnv, modeFromEnv,
} from './keep-going-core.mjs';
import { buildJudgeInput, pickJudge, runJudge } from './judge.mjs';

// When a (GPT) model ends a run early (asks for permission, announces the next step
// without doing it, hands back a plan or a list of remaining work, soft-refuses, or
// says it changed nothing) this requests a bounded number of continuations with a
// short "decide and finish" nudge. It never runs tools, changes settings or the model.
// The budget is derived from the transcript, so it survives reloads and restarts.
const EDIT_TOOLS = new Set(['edit', 'write', 'multi_edit', 'apply_patch', 'codemode']);
// Shell tools may also write files; only the judge is told, the regex stays strict.
// A shell call counts when it looks like a write (the codex hook's EDIT_BODY idea), so
// read-only runs still report "no" (megai#1684). Quoted text is masked first, so a
// grep pattern such as "cat >" or 'a > b' never counts as a write.
const SHELL_TOOLS = new Set(['bash', 'ipython']);
const unquote = (s: string): string => s.replace(/'[^']*'|"(?:\\.|[^"\\])*"/g, "''");
const SH_WRITE = /(?:^|[;&|(`]|&&|\|\|)\s*(?:sudo\s+)?(?:mv|cp|rm|touch|mkdir|tee|ln|install|truncate|patch|apply_patch|sed\s+-i|perl\s+-p?i|git\s+(?:commit|apply|checkout|restore|mv|rm|am|stash))\b|\|\s*tee\b|\*\*\* Begin Patch|(?<![\d&>=<-])>>?\s*(?!&|\/dev\/null\b)[^\s;&|<>]/m;
const INTERP = /(?:^|[;&|(\s])(?:python3?|node|ruby|perl)\s+(?:-[ce]\b|-\s*<<)/m;
const W = String.raw`(?<![\w.])`;
const PY_WRITE = new RegExp(String.raw`%%writefile|\.open\(\s*(?:mode\s*=\s*)?["'][wax]|(?<![\w])open\((?:[^()]|\([^()]*\))*,\s*(?:mode\s*=\s*)?["'][wax]|\.write_(?:text|bytes)\(|\.to_(?:csv|json|parquet|excel|pickle|feather)\(|${W}(?:json|pickle)\.dump\(|${W}np\.save|${W}shutil\.(?:copy|move|rmtree)|${W}os\.(?:rename|replace|remove|unlink|makedirs|mkdir)\(|writeFile`, 'i');
const shWrites = (cmd: string): boolean =>
  SH_WRITE.test(unquote(cmd).replace(/\d?>&\d/g, ' ')) || (INTERP.test(cmd) && PY_WRITE.test(cmd));
const pyShell = (code: string): string[] => {
  const out: string[] = [];
  const cell = /^%%(?:bash|sh|script\s+\w+)\s*\n([\s\S]*)/.exec(code);
  if (cell) return [cell[1]];
  for (const m of code.matchAll(/^\s*!(.*)$/gm)) out.push(m[1]);
  for (const m of code.matchAll(/\b(?:bash|os\.system|subprocess\.\w+|check_output)\(\s*[rf]?(?:"""([\s\S]*?)"""|'''([\s\S]*?)'''|"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)')/g))
    out.push((m[1] ?? m[2] ?? m[3] ?? m[4] ?? '').replace(/\\(["'\\])/g, '$1'));
  return out;
};
const shellWrite = (c: any): boolean => {
  const name = String(c?.name ?? '').toLowerCase();
  if (!SHELL_TOOLS.has(name)) return false;
  let a = c?.arguments;
  if (typeof a === 'string') { try { a = JSON.parse(a); } catch { return true; } }
  const body = String((name === 'bash' ? a?.command : a?.code) ?? '');
  if (!body) return false;
  if (name === 'bash') return shWrites(body);
  return PY_WRITE.test(body) || pyShell(body).some(shWrites);
};
// Custom messages that start a new unit of work, with a fresh budget (a Factory task).
const SEGMENT_TYPES = new Set(['megai-factory']);

function textOf(content: unknown): string {
  if (typeof content === 'string') return content;
  if (!Array.isArray(content)) return '';
  return content
    .filter((c: any) => c && c.type === 'text' && typeof c.text === 'string')
    .map((c: any) => c.text)
    .join('\n');
}

const toolCalls = (m: any): any[] => (Array.isArray(m?.content) ? m.content.filter((c: any) => c?.type === 'toolCall') : []);
const isOwn = (m: any) => m?.role === 'custom' && m.customType === CUSTOM_TYPE;

// Factory verifies these hand-offs itself from Brokan and Git.
const FACTORY_MARKER = /^(?:FACTORY_PAUSE|FACTORY_READY|FACTORY_DELIVERED\b.*)$/m;

type Verdict = { reason: string; round: number; max: number; missing?: string };
type JudgeCase = { judge: { request: string; reply: string; calls: any[]; edited: boolean; shell: boolean; round: number; max: number } };

/** Regex verdict only (no model call). Exported for tests. */
export function decide(event: any, model: any, env: NodeJS.ProcessEnv = process.env): Verdict | null {
  const result = assess(event, model, env);
  return result && 'reason' in result ? result : null;
}

/** Regex verdict, or the evidence for the judge when the regex found no early stop. */
export function assess(event: any, model: any, env: NodeJS.ProcessEnv = process.env): Verdict | JudgeCase | null {
  const mode = modeFromEnv(env);
  if (mode === 'off') return null;
  if (mode === 'gpt' && !isGptModel(model)) return null;
  if (event?.outcome !== 'completed' || event.continue) return null;
  const preview = event.context;
  // canContinue is false after a final assistant reply; the appended
  // custom_message is what makes the next provider request valid.
  if (!preview || (preview.pendingMessages?.length ?? 0) > 0) return null;

  // contextMessages keep custom messages (agentmemory recall, this nudge) as role
  // "custom", so the last "user" is the real prompt; llmMessages folds them into
  // user turns. Fall back to llmMessages only if the preview lacks them.
  const messages: any[] = preview.contextMessages?.length ? preview.contextMessages : (preview.llmMessages ?? []);
  let start = -1;
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m?.role === 'user' || (m?.role === 'custom' && SEGMENT_TYPES.has(m.customType))) { start = i; break; }
  }
  if (start < 0) return null;
  if (messages[start].role === 'user' && isQuestionPrompt(textOf(messages[start].content))) return null;

  const segment = messages.slice(start + 1);
  const max = maxFromEnv(env);
  const nudges = segment.filter(isOwn).length;
  if (nudges >= max) return null;

  const assistants = segment.filter((m) => m?.role === 'assistant');
  const final = assistants[assistants.length - 1];
  if (!final || toolCalls(final).length) return null;
  const finalText = textOf(final.content);

  if (nudges > 0) {
    // Since the last nudge: the same reply again, or a second text-only answer in a
    // row, means the model is not moving; stop instead of looping.
    const lastOwn = segment.map(isOwn).lastIndexOf(true);
    const before = segment.slice(0, lastOwn).filter((m) => m?.role === 'assistant').at(-1);
    const after = segment.slice(lastOwn + 1);
    if (before && fingerprint(textOf(before.content)) === fingerprint(finalText)) return null;
    const textOnly = !after.some((m) => m?.role === 'assistant' && toolCalls(m).length);
    if (textOnly && nudges > 1) {
      const prevOwn = segment.map(isOwn).lastIndexOf(true, lastOwn - 1);
      const between = segment.slice(prevOwn + 1, lastOwn);
      if (!between.some((m) => m?.role === 'assistant' && toolCalls(m).length)) return null;
    }
  }

  const calls = assistants.flatMap(toolCalls);
  const edited = calls.some((c: any) => EDIT_TOOLS.has(String(c.name ?? '').toLowerCase()));
  const reason = classifyFinal(finalText, { edited, toolsRan: calls.length > 0 });
  if (reason) return { reason, round: nudges + 1, max };
  if (!env.MEGAI_KEEP_GOING_JUDGE?.includes('/') || !finalText.trim() || isReservedBlock(finalText) || FACTORY_MARKER.test(finalText)) return null;
  const shell = calls.some(shellWrite);
  return { judge: { request: textOf(messages[start].content), reply: finalText, calls, edited, shell, round: nudges + 1, max } };
}

/** Full decision: regex first, then the independent judge. Exported for tests. */
export async function decideWithJudge(event: any, ctx: any, env: NodeJS.ProcessEnv = process.env): Promise<Verdict | null> {
  const result = assess(event, ctx?.model, env);
  if (!result) return null;
  if ('reason' in result) return result;
  const registry = ctx?.modelRegistry;
  if (!registry) return null;
  const judge = pickJudge(registry, ctx.model, env);
  if (!judge) return null;
  const verdict = await runJudge(registry, judge, buildJudgeInput(result.judge), ctx?.signal);
  if (verdict?.verdict !== 'continue') return null;
  return { reason: 'judge', round: result.judge.round, max: result.judge.max, missing: verdict.missing };
}

export default function (pi: ExtensionAPI) {
  pi.on('agent_before_settle', async (event: any, ctx: any) => {
    try {
      const verdict = await decideWithJudge(event, ctx);
      // Another handler may have continued or input may have arrived while the judge ran.
      if (verdict && (event.continue || ctx?.hasPendingMessages?.())) return;
      if (process.env.MEGAI_KEEP_GOING_DEBUG) {
        console.error('[keep-going]', JSON.stringify({ outcome: event?.outcome, cont: event?.continue, pending: event?.context?.pendingMessages?.length, model: ctx?.model && { p: ctx.model.provider, id: ctx.model.id }, verdict }));
      }
      if (!verdict) return;
      return {
        entries: [...(event.entries ?? []), {
          type: 'custom_message', customType: CUSTOM_TYPE, display: true,
          content: buildNudge(verdict.reason, verdict.round, verdict.max, verdict.missing),
          details: verdict,
        }],
        continue: true,
      };
    } catch {
      return; // fail open: never break settlement
    }
  });
}
