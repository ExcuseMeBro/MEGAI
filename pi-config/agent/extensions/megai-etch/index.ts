import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';

// Etch (https://github.com/francogalfre/etch) has no Pi integration. This forwards Pi's events
// to `etch hook` in Claude Code's payload format, the one Etch also answers the first prompt
// for, and puts what it prints into the system prompt. Without the binary it does nothing;
// a failed or slow hook never breaks the session.
const TIMEOUT_MS = 5000;
const TOOL_NAMES: Record<string, string> = { bash: 'Bash', edit: 'Edit', write: 'Write' };

const textOf = (content: unknown): string =>
  typeof content === 'string'
    ? content
    : Array.isArray(content)
      ? content.filter((part: any) => part?.type === 'text').map((part: any) => part.text).join('\n')
      : '';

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

  const run = (event: string, payload: Record<string, unknown>): Promise<string> =>
    new Promise((resolve) => {
      let output = '';
      const child = spawn(binary, ['hook', event, '--agent', 'claude-code'], { stdio: ['pipe', 'pipe', 'ignore'], timeout: TIMEOUT_MS });
      child.stdout.on('data', (chunk) => (output += chunk));
      child.on('error', () => resolve(''));
      child.on('close', () => resolve(output.trim()));
      child.stdin.on('error', () => {});
      child.stdin.end(JSON.stringify(payload));
    });

  // One queue keeps the journal in event order.
  let queue: Promise<unknown> = Promise.resolve();
  const send = (ctx: any, event: string, fields: Record<string, unknown> = {}): Promise<string> => {
    const payload = { session_id: ctx.sessionManager.getSessionId(), cwd: ctx.cwd, hook_event_name: event, ...fields };
    const next = queue.then(() => run(event, payload)).catch(() => '');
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
    memory ??= await send(ctx, 'SessionStart', { source: 'startup' });
    // Etch answers only the first prompt of a session with matching memories.
    if (event.prompt) matches ||= await send(ctx, 'UserPromptSubmit', { prompt: event.prompt });
    const text = [memory, matches].filter(Boolean).join('\n\n');
    if (text) event.systemPromptOptions.sections['etch-memory'] = text;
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
    await send(ctx, 'Stop', { last_assistant_message });
  });

  pi.on('session_shutdown', async (_event: any, ctx: any) => {
    await send(ctx, 'SessionEnd');
  });
}
