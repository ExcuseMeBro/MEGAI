import assert from 'node:assert/strict';
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';

// A fake `etch` that logs each hook's event and payload and answers like the real one.
async function load(body) {
  const dir = mkdtempSync(join(tmpdir(), 'megai-etch-'));
  const log = join(dir, 'log');
  const binary = join(dir, 'etch');
  writeFileSync(binary, `#!/bin/sh\nread -r payload\nprintf '%s %s\\n' "$2" "$payload" >> '${log}'\n${body}\n`);
  chmodSync(binary, 0o755);
  process.env.ETCH_BINARY = binary;
  const { default: extension } = await import('../pi-config/agent/extensions/megai-etch/index.ts');
  const handlers = {};
  extension({ on: (name, handler) => (handlers[name] = handler), registerMcpServer() {}, registerCapabilities() {} });
  const ctx = { cwd: dir, sessionManager: { getSessionId: () => 's1' } };
  return {
    emit: (name, event = {}) => handlers[name]?.(event, ctx),
    async prompt(text) {
      const sections = {};
      await handlers.before_agent_start({ prompt: text, systemPromptOptions: { sections } }, ctx);
      return sections['etch-memory'];
    },
    events: () => readFileSync(log, 'utf8').trim().split('\n').map((line) => line.split(' ')[0]),
    done: () => rmSync(dir, { recursive: true, force: true }),
  };
}

const answers = `case "$2" in SessionStart) echo INDEX;; UserPromptSubmit) echo MATCH;; esac`;

test('records every prompt and keeps the first matches in the system prompt', async () => {
  const etch = await load(answers);
  assert.equal(await etch.prompt('one'), 'INDEX\n\nMATCH');
  assert.equal(await etch.prompt('two'), 'INDEX\n\nMATCH');
  await etch.emit('input', { text: 'steer this', streamingBehavior: 'steer' });
  await etch.emit('input', { text: 'idle input' });
  await etch.emit('session_shutdown');
  assert.deepEqual(etch.events(), ['SessionStart', 'UserPromptSubmit', 'UserPromptSubmit', 'UserPromptSubmit', 'SessionEnd']);
  etch.done();
});

test('a failing hook injects nothing and is retried', async () => {
  const etch = await load(`echo broken; exit 1`);
  assert.equal(await etch.prompt('one'), undefined);
  assert.equal(await etch.prompt('two'), undefined);
  assert.equal(etch.events().filter((name) => name === 'SessionStart').length, 2);
  etch.done();
});

test('a hook that ignores SIGTERM cannot stall a prompt', { timeout: 20000 }, async () => {
  const etch = await load(`trap '' TERM; exec sleep 30`);
  const started = Date.now();
  await etch.prompt('one');
  assert.ok(Date.now() - started < 8000);
  etch.done();
});
