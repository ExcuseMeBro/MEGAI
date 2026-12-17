import { test } from 'node:test';
import assert from 'node:assert/strict';
import install from './index.ts';
import { mkdtempSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { delegateProgress } from '../megai-rpc-hold/index.ts';
import { capPlan, resolveConfig } from '../megai-budget-guard/core.mjs';

function hooks() {
  const handlers = {};
  install({ on: (event, fn) => { handlers[event] = fn; } });
  return handlers;
}
const { message_end, tool_call, tool_result } = hooks();
const text = text => ({ type: 'text', text });

test('only canonical tool calls reach Pi validation; preserve ids and original message', () => {
  const call = (name, args) => ({ type: 'toolCall', id: name, name, arguments: args });
  const content = [
    text('intro'),
    call('write', { file_path: 'f', text: '' }),
    call('edit', { file: 'f', edits: [{ old_str: 'a', new_string: 'b' }] }),
    call('bash', { cmd: 'echo hi', timeoutSeconds: 7 }),
    call('read', { filename: 'f', start_line: 5, lines: 6 }),
    call('edit', { path: 'f', old: 'a', new: '' }),
    call('other', { cmd: 'foo' }),
    call('bash', { cmd: 'x', script: 'y' }),
    call('write', { path: 'file', filename: 'other', content: 'ok' }),
  ];
  const message = { role: 'assistant', stopReason: 'toolUse', content };
  const result = message_end({ message }).message.content;
  assert.deepEqual(result.slice(1, 6), [
    call('write', { path: 'f', content: '' }),
    call('edit', { path: 'f', edits: [{ oldText: 'a', newText: 'b' }] }),
    call('bash', { command: 'echo hi', timeout: 7 }),
    call('read', { path: 'f', offset: 5, limit: 6 }),
    call('edit', { path: 'f', oldText: 'a', newText: '' }),
  ]);
  for (const i of [0, 6, 7, 8]) assert.equal(result[i], content[i]);
  assert.equal(content[2].arguments.edits[0].old_str, 'a');
  assert.equal(message_end({ message: { ...message, stopReason: 'aborted' } }), undefined);
});

test('default timeout respects explicit values and does not affect other tools', () => {
  for (const [toolName, timeout, expected] of [['bash', undefined, 600], ['bash', 7200, 7200],
    ['bash', 0, 0], ['other', undefined, undefined]]) {
    const input = { timeout };
    tool_call({ toolName, input });
    assert.equal(input.timeout, expected);
  }
});

test('long logs retain recovery path, first and last lines, error and raw output', () => {
  const raw = { output: 'start\n' + 'line\n'.repeat(5000) + 'end', exit_code: 7, wall_time_seconds: 31 };
  const event = { toolName: 'bash', structuredContent: raw, isError: true,
    details: { fullOutputPath: '/tmp/log', truncation: { truncated: true } },
    content: [text('tail\n[Full output: /tmp/log]\nCommand exited with code 7')] };
  const result = tool_result(event);
  assert.equal(result.structuredContent, raw);
  assert.match(result.content[0].text, /^start\n.*middle omitted.*end\n\[Full output: \/tmp\/log\]\nCommand exited with code 7\n\[elapsed: 31s\]$/s);
  assert.ok(result.content[0].text.length < 12200);
  assert.equal(tool_result({ ...event, parentToolCallId: 'script' }), undefined);
  for (const details of [undefined, event.details]) {
    const failed = { ...raw, wall_time_seconds: 1, full_output_error: 'disk full' };
    assert.equal(tool_result({ ...event, details, structuredContent: failed }), undefined);
  }
  assert.equal(tool_result({ ...event, structuredContent: undefined }), undefined);
});

test('collapse only repeated percentage redraws, leave differing lines and CRLF intact', () => {
  const shell = output => tool_result({ toolName: 'bash', content: [text(output)],
    structuredContent: { output, exit_code: 0 } });
  assert.equal(shell('1%\r2%\r5%\r100%').content[0].text, '1% [… progress …] 100%');
  assert.equal(shell('1%\r2% warning\r5%\r100%'), undefined);
  assert.equal(shell('1%\r\n2%\r\n5%\r\n100%'), undefined);
});

test('labels escape controls, do not include directories or change image bytes, also in codemode', () => {
  const note = 'Read image file [image/png]';
  const image = { type: 'image', data: 'unchanged', mimeType: 'image/png' };
  const event = { toolName: 'read', input: { path: '/dir/a\n\u202eb.png' }, parentToolCallId: 'script',
    content: [text(note), image], structuredContent: { ...image, note } };
  const result = tool_result(event);
  assert.equal(result.content[0].text, note + '\nFilename: "a\\n�b.png"');
  assert.equal(result.content[1], image);
  assert.deepEqual(result.structuredContent, { ...image, note: result.content[0].text });
  assert.equal(tool_result({ ...event, ...result }), undefined);
  assert.equal(tool_result({ ...event, isError: true }), undefined);
});

test('edit summaries exclude file context and never replace failure output', () => {
  const event = { toolName: 'edit', details: { diff: 'other line' }, content: [text('Successfully replaced 1 block.')],
    input: { edits: [{ oldText: 'x', newText: 'y' }] } };
  assert.equal(tool_result(event).content[0].text, 'Successfully replaced 1 block.\n- x\n+ y');
  assert.equal(tool_result({ ...event, isError: true }), undefined);
  assert.equal(tool_result({ ...event, parentToolCallId: 'script' }), undefined);
});

test('write counts UTF-8 bytes and logical lines, including empty files', () => {
  for (const [content, lines, bytes] of [['', 0, 0], ['a\n', 1, 2], ['é\r\nb', 2, 5]]) {
    const event = { toolName: 'write', input: { content }, content: [text('Successfully wrote to file')] };
    assert.equal(tool_result(event).content[0].text, 'Successfully wrote to file (' + lines + ' lines, ' + bytes + ' bytes)');
  }
});

function transform(name, args, stopReason = 'toolUse') {
  const call = { type: 'toolCall', id: 'a', name, arguments: args };
  const message = { role: 'assistant', stopReason, content: [call] };
  return message_end({ message })?.message ?? message;
}

test('the session exposes the 10 minute default to the delegate stall guard', t => {
  const dir = mkdtempSync(join(tmpdir(), 'oppi-rpc-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const file = join(dir, 'del_test.session.jsonl');
  for (const reason of ['toolUse', 'stop']) {
    for (const args of [{ command: 'pwd' }, { command: 'pwd', timeout: null }]) {
      const message = transform('bash', args, reason);
      writeFileSync(file, JSON.stringify({ type: 'message', message }) + '\n');
      const last = statSync(file).mtimeMs;
      assert.equal(delegateProgress('del_test', last, dir).budgetMs, 720000);
      assert.equal(delegateProgress('del_test', last + 720001, dir).stuck, true);
    }
  }
  for (const reason of ['length', 'error', 'aborted'])
    assert.deepEqual(transform('bash', { cmd: 'pwd' }, reason).content[0].arguments, { cmd: 'pwd' });
});

test('a conflict prevents all alias translations, including nested edits', () => {
  for (const [name, args] of [
    ['write', { path: 'existing', filename: 'new', text: 'replacement' }],
    ['edit', { file: 'f', edits: [{ old: 'x', old_str: 'y', new: 'z' }] }],
    ['bash', { cmd: 'pwd', timeoutSeconds: 3, timeout_sec: 5 }],
    ['edit', { file: 'f', edits: { oldText: 'a', old_string: 'b', newText: 'c' } }],
    ['edit', { file: 'f', edits: '[{"oldText":"a","newText":"b"}]' }],
    ['edit', { file: 'f', old: 'q', new: 'r', edits: [{ oldText: 'a', newText: 'b' }] }],
    ['edit', { file: 'f', newText: 'q', edits: [{ old: 'a', new: 'b' }] }],
  ]) assert.deepEqual(transform(name, args).content[0].arguments, args);
});

test('malformed values cannot activate mutations or commands through aliases', () => {
  for (const [name, args] of [
    ['write', { file_path: 'f', data: null }],
    ['write', { file_path: 'f', content: null }],
    ['write', { filename: 42, contents: 'bad' }],
    ['edit', { file: 'f', old: 'a', new: null }],
    ['edit', { file: 'f', edits: [{ old: 'a', newText: null }] }],
    ['edit', { file: 'f', edits: [{ old: 'a' }] }],
    ['bash', { cmd: false }],
  ]) assert.deepEqual(transform(name, args).content[0].arguments, args);
});

test('fresh worker restore loads hooks from the Pi extensions directory', async t => {
  const home = mkdtempSync(join(tmpdir(), 'oppi-home-'));
  t.after(() => rmSync(home, { recursive: true, force: true }));
  execFileSync('sh', ['./restore.sh'], { cwd: import.meta.dirname, env: { ...process.env, HOME: home } });
  const installed = await import(join(home, '.pi/agent/extensions/megai-oppi/index.ts'));
  const events = {};
  installed.default({ on: (key, fn) => { events[key] = fn; } });
  const content = [{ type: 'toolCall', name: 'bash', arguments: { cmd: 'pwd' } }];
  const result = events.message_end({ message: { role: 'assistant', stopReason: 'stop', content } });
  assert.deepEqual(result.message.content[0].arguments, { command: 'pwd', timeout: 600 });
});

test('feedback fits the budget guard even when the native tail was small', () => {
  const config = resolveConfig({}, { MEGAI_BUDGET_GUARD: 'enforce' });
  const tail = 'x\n'.repeat(2000);
  const details = { fullOutputPath: '/tmp/log', truncation: { truncated: true } };
  for (const saved of [true, false]) {
    const output = saved ? 'a'.repeat(15000) + tail : 'b'.repeat(7999);
    const event = { toolName: 'bash', details: saved ? details : undefined,
      content: [text(saved ? tail + '[Full output: /tmp/log]' : output)],
      structuredContent: { output, exit_code: 0, wall_time_seconds: 31 } };
    assert.equal(capPlan(event, config), null);
    const result = { ...event, ...tool_result(event) };
    assert.ok(!capPlan(result, config), 'Oppi exceeded a previously satisfied 8000 character cap');
    if (saved) assert.match(result.content[0].text, /^aaa.*Full output: \/tmp\/log/s);
  }
});

test('ambiguous measurements and oversized progress frames are not condensed', () => {
  const huge = '[' + '#'.repeat(257) + '] 1%';
  for (const output of ['CPU 10%\rCPU 99%\rCPU 80%\rCPU 10%', '10%\r99%\r80%\r100%', Array(4).fill(huge).join('\r')]) {
    const event = { toolName: 'bash', content: [text(output)], structuredContent: { output, exit_code: 0 } };
    assert.ok(!tool_result(event));
  }
});

test('off switch installs no hooks', () => {
  const old = process.env.MEGAI_OPPI;
  try {
    process.env.MEGAI_OPPI = '0';
    assert.deepEqual(hooks(), {});
  } finally {
    if (old === undefined) delete process.env.MEGAI_OPPI;
    else process.env.MEGAI_OPPI = old;
  }
});
