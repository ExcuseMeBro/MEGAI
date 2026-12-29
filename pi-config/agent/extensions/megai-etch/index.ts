import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';

// Etch (https://github.com/francogalfre/etch) has no Pi integration. This forwards Pi's events
// to `etch hook` in Claude Code's payload format, the one Etch also answers the first prompt
// for, and puts what it prints into the system prompt. Without the binary it does nothing;
// a failed or stuck hook never breaks or stalls the session.
const HOOK_TIMEOUT_MS = 5000;
const WAIT_MS = 6000; // the longest a handler holds Pi up, however long the queue is
const TOOL_NAMES: Record<string, string> = { bash: 'Bash', edit: 'Edit', write: 'Write' };

const textOf = (content: unknown): string =>
  typeof content === 'string'
    ? content
    : Array.isArray(content)
      ? content.filter((part: any) => part?.type === 'text').map((part: any) => part.text).join('\n')
      : '';

const within = (work: Promise<unknown>): Promise<void> =>
  new Promise((resolve) => {
    const timer = setTimeout(resolve, WAIT_MS);
    void work.finally(() => {
      clearTimeout(timer);
      resolve();
    });
  });

export default function (pi: ExtensionAPI) {
  const binary = process.env.ETCH_BINARY ?? join(homedir(), '.etch', 'bin', 'etch');
  if (!existsSync(binary)) return;

  pi.registerCapabilities?.({ messagesReadOnly: true });
  pi.registerMcpServer('etch', {
    command: binary,
    args: ['mcp'],
    exposure: 'codemode',
    description: "This project's automatic memory: etch_context reads one entry, etch_search finds more.",
  });

  // undefined when the hook failed, so its output is never used and the caller can retry.
  const run = (event: string, payload: Record<string, unknown>): Promise<string | undefined> =>
    new Promise((resolve) => {
      let output = '';
      const child = spawn(binary, ['hook', event, '--agent', 'claude-code'], { stdio: ['pipe', 'pipe', 'ignore'] });
      const timer = setTimeout(() => {
        child.kill('SIGKILL');
        child.stdout.destroy();
        resolve(undefined);
      }, HOOK_TIMEOUT_MS);
      const finish = (result: string | undefined) => {
        clearTimeout(timer);
        resolve(result);
      };
      child.stdout.on('data', (chunk) => (output += chunk));
      child.on('error', () => finish(undefined));
      child.on('close', (code) => finish(code === 0 ? output.trim() : undefined));
      child.stdin.on('error', () => {});
      child.stdin.end(`${JSON.stringify(payload)}\n`);
    });

  // One queue keeps the journal in event order.
  let queue: Promise<unknown> = Promise.resolve();
  const send = (ctx: any, event: string, fields: Record<string, unknown> = {}): Promise<string | undefined> => {
    const payload = { session_id: ctx.sessionManager.getSessionId(), cwd: ctx.cwd, hook_event_name: event, ...fields };
    const next = queue.then(() => run(event, payload)).catch(() => undefined);
    queue = next;
    return next;
  };

  let memory: string | undefined;
  let matches = '';
  let answer = '';

  pi.on('session_start', () => {
    memory = undefined;
    matches = '';
    answer = '';
  });

  pi.on('before_agent_start', async (event: any, ctx: any) => {
    await within(
      (async () => {
        memory ??= await send(ctx, 'SessionStart', { source: 'startup' });
        if (!event.prompt) return;
        // Every prompt is recorded; Etch answers only the first one that matches.
        const found = await send(ctx, 'UserPromptSubmit', { prompt: event.prompt });
        matches ||= found ?? '';
      })(),
    );
    const text = [memory, matches].filter(Boolean).join('\n\n');
    if (text) event.systemPromptOptions.sections['etch-memory'] = text;
  });

  // Steering and follow-ups join a running run, so before_agent_start never sees them.
  pi.on('input', (event: any, ctx: any) => {
    if (event.streamingBehavior && event.text) void send(ctx, 'UserPromptSubmit', { prompt: event.text });
  });

  pi.on('tool_result', (event: any, ctx: any) => {
    const tool_name = TOOL_NAMES[event.toolName];
    if (!tool_name) return;
    const output = textOf(event.content);
    const tool_input = tool_name === 'Bash' ? { command: event.input?.command } : { file_path: event.input?.path };
    if (event.isError) void send(ctx, 'PostToolUseFailure', { tool_name, tool_input, error: output });
    else void send(ctx, 'PostToolUse', { tool_name, tool_input, tool_response: { stdout: tool_name === 'Bash' ? output : '' } });
  });

  pi.on('message_end', (event: any) => {
    if (event.message?.role === 'assistant') answer = textOf(event.message.content) || answer;
  });

  pi.on('agent_settled', async (_event: any, ctx: any) => {
    if (!answer) return;
    const last_assistant_message = answer;
    answer = '';
    await within(send(ctx, 'Stop', { last_assistant_message }));
  });

  pi.on('session_shutdown', async (_event: any, ctx: any) => {
    await within(send(ctx, 'SessionEnd'));
  });
}
