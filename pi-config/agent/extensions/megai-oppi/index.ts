import { basename } from 'node:path';
import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';

type Args = Record<string, unknown>;
type Names = Record<string, string[]>;
const pathNames = { path: ['file_path', 'filePath', 'filename', 'file', 'absolute_path'] };
const replacement = { oldText: ['old_string', 'old_str', 'old'], newText: ['new_string', 'new_str', 'new'] };
const names = new Map<string, Names>([
  ['bash', { command: ['cmd', 'script'], timeout: ['timeout_seconds', 'timeoutSeconds', 'timeout_sec'] }],
  ['read', { ...pathNames, offset: ['start_line', 'line'], limit: ['lines', 'max_lines'] }],
  ['edit', pathNames],
  ['write', { ...pathNames, content: ['contents', 'text', 'data'] }],
]);

function record(value: unknown): value is Args {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

// Translate only unambiguous fields. Pi still validates and runs every guard on
// the canonical call. Never register an otherwise disabled tool.
function rename(args: Args, fields: Names) {
  let out = args;
  for (const [key, aliases] of Object.entries(fields)) {
    const present = aliases.filter(name => Object.hasOwn(args, name));
    if (!present.length) continue;
    if (present.length > 1 || Object.hasOwn(args, key)) return undefined;
    const value = args[present[0]];
    if (['timeout', 'offset', 'limit'].includes(key) ? !Number.isFinite(value) : typeof value !== 'string')
      return undefined;
    if (out === args) out = { ...args };
    out[key] = value;
    delete out[present[0]];
  }
  return out;
}

function normalizeEdit(value: unknown) {
  const edit = record(value) && rename(value, replacement);
  if (edit && typeof edit.oldText === 'string' && typeof edit.newText === 'string') return edit;
}

function normalize(name: string, args: Args) {
  const fields = names.get(name);
  if (!fields || !record(args)) return args;
  const out = rename(args, fields);
  if (!out) return args;
  if (name === 'bash') {
    if (typeof out.command !== 'string' || (out.timeout != null && !Number.isFinite(out.timeout))) return args;
    // Pi drops optional nulls during validation. Persist the actual deadline for rpc-hold.
    return out.timeout == null ? { ...out, timeout: 600 } : out;
  }
  if (typeof out.path !== 'string' || (name === 'write' && typeof out.content !== 'string')) return args;
  if (name !== 'edit') return out;
  if (!Object.hasOwn(out, 'edits')) return normalizeEdit(out) ?? args;
  // Never activate Pi's permissive single-object or encoded edit fallback by translating a path.
  if (!Array.isArray(out.edits) || !out.edits.length ||
      Object.entries(replacement).some(([key, aliases]) => [key, ...aliases].some(k => Object.hasOwn(out, k))))
    return args;
  const original = out.edits;
  const edits = original.map(normalizeEdit);
  if (edits.includes(undefined)) return args;
  return edits.some((edit, i) => edit !== original[i]) ? { ...out, edits } : out;
}

function excerpt(text: string, cap: number) {
  if (text.length <= cap) return text;
  const head = Math.floor(cap / 3);
  const tail = text.length - (cap - head);
  const before = text.lastIndexOf('\n', head);
  const after = text.indexOf('\n', tail);
  return text.slice(0, before > head / 2 ? before : head) + '\n[… middle omitted …]\n' +
    text.slice(after >= tail && after < tail + head ? after + 1 : tail);
}

// Collapse only runs of percentage redraws, not arbitrary CR-delimited logs.
function progress(text: string) {
  if (!text.includes('\r')) return text;
  return text.replace(/(?:^|(?<=\n))[^\r\n]*\r(?!\n)[^\n]*/g, line => {
    const frames = line.split(/\r(?!\n)/);
    if (frames.length < 4) return line;
    let previous = -1;
    for (const frame of frames) {
      if (frame.length > 256) return line;
      const match = /^\s*(?:\[[#=.> -]+\]\s*)?(\d{1,3}(?:\.\d{1,2})?)%\s*$/.exec(frame);
      if (!match || Number(match[1]) < previous || Number(match[1]) > 100) return line;
      previous = Number(match[1]);
    }
    return frames[0] + ' [… progress …] ' + frames.at(-1);
  });
}

function shellText(text: string, raw: Args, details: unknown) {
  if (typeof raw.output !== 'string' || typeof raw.exit_code !== 'number') return;
  // A prior budget guard may have already accepted this short native tail.
  // Never grow past the smallest allowed guard cap or the original length.
  const limit = Math.max(2000, text.length);
  let body = text;
  // Use Pi's in-memory head/tail and existing spool only. Never open a path
  // supplied by command output, or discard the middle without a recovery file.
  if (record(details) && typeof details.fullOutputPath === 'string' &&
      record(details.truncation) && details.truncation.truncated === true &&
      details.fullOutputPath && text.includes('Full output: ' + details.fullOutputPath + ']') &&
      !raw.full_output_error && (!raw.truncated || raw.full_output_path === details.fullOutputPath)) {
    let suffix = '\n[Full output: ' + details.fullOutputPath + ']';
    if (raw.exit_code !== 0) suffix += '\nCommand exited with code ' + raw.exit_code;
    const cap = Math.min(12000, limit - suffix.length - 64);
    if (cap < 100) return;
    body = excerpt(progress(raw.output), cap) + suffix;
  } else if (raw.exit_code === 0 && text === raw.output) {
    body = progress(text) || '(no output)';
  }
  if (typeof raw.wall_time_seconds === 'number' && raw.wall_time_seconds >= 30) {
    const timed = body + '\n[elapsed: ' + raw.wall_time_seconds + 's]';
    if (timed.length <= limit) body = timed;
  }
  return body === text || body.length > limit ? undefined : body;
}

// Only echo the supplied replacements. Native diff context can include unrelated
// lines (even secrets) when a call changed a small portion of a configuration.
function changes(input: Args, details: unknown) {
  if (!record(details) || typeof details.diff !== 'string' || !Array.isArray(input.edits)) return;
  const lines = [];
  let size = 0;
  for (const edit of input.edits) {
    if (!record(edit) || typeof edit.oldText !== 'string' || typeof edit.newText !== 'string') return;
    if (size >= 900) { lines.push('[… more edits …]'); break; }
    const pair = '- ' + excerpt(edit.oldText, 400) + '\n+ ' + excerpt(edit.newText, 400);
    size += pair.length;
    lines.push(pair);
  }
  return lines.join('\n');
}

export default function oppi(pi: ExtensionAPI) {
  if (process.env.MEGAI_OPPI === '0') return;

  pi.on('message_end', ({ message }) => {
    if (message.role !== 'assistant' || (message.stopReason !== 'toolUse' && message.stopReason !== 'stop')) return;
    const content = message.content.map(block => {
      if (block.type !== 'toolCall') return block;
      const args = normalize(block.name, block.arguments);
      return args === block.arguments ? block : { ...block, arguments: args };
    });
    if (content.some((block, i) => block !== message.content[i])) return { message: { ...message, content } };
  });

  pi.on('tool_call', event => {
    if (event.toolName === 'bash' && event.input.timeout == null) event.input.timeout = 600;
  });

  pi.on('tool_result', event => {
    const { input, content, structuredContent: raw, details, toolName } = event;
    const [first, image] = content;
    if (first?.type !== 'text') return;
    if (toolName === 'read' && !event.isError && process.env.MEGAI_IMAGE_LABEL !== '0' &&
        typeof input.path === 'string' && input.path && content.length === 2 && image.type === 'image' &&
        first.text.startsWith('Read image file [') && !first.text.includes('\nFilename: ')) {
      if (raw !== undefined && (!record(raw) || raw.type !== 'image' || raw.note !== first.text)) return;
      const file = JSON.stringify(basename(input.path)).replace(/[\p{Cf}\p{Zl}\p{Zp}\u007f-\u009f]/gu, '�');
      const text = first.text + '\nFilename: ' + file;
      return { content: [{ ...first, text }, image], structuredContent: raw && { ...raw, note: text } };
    }
    if (event.parentToolCallId || content.length !== 1) return;
    let text;
    if (toolName === 'bash' && record(raw)) {
      text = shellText(first.text, raw, details);
    } else if (!event.isError && toolName === 'edit' && first.text.startsWith('Successfully replaced ')) {
      const diff = changes(input, details);
      if (diff) text = first.text + '\n' + diff;
    } else if (!event.isError && toolName === 'write' && first.text.startsWith('Successfully wrote ') &&
               typeof input.content === 'string') {
      const data = input.content;
      let lines = Number(!!data && !data.endsWith('\n'));
      for (let i = 0; i < data.length; i++) if (data[i] === '\n') lines++;
      text = first.text + ' (' + lines + ' lines, ' + Buffer.byteLength(data) + ' bytes)';
    }
    if (text !== undefined && text.length <= Math.max(2000, first.text.length))
      return { content: [{ ...first, text }], structuredContent: raw };
  });
}
