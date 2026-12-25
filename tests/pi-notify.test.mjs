import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

// megai#1796: a settled run in a watched Pi session reports its duration to megai-notify.
const EXT = fileURLToPath(new URL('../pi-config/agent/extensions/megai-notify/index.ts', import.meta.url));
const mod = await import(pathToFileURL(EXT).href);

function load(mode, bin) {
  const h = {};
  const calls = [];
  mod.default({ on: (e, f) => (h[e] = f) }, (b, args) => calls.push([b, args]), bin);
  return { h, calls, ctx: { mode, cwd: '/work/shop' } };
}

test('sendArgs: seconds from the run start, cwd optional, nothing without a start', () => {
  assert.deepEqual(mod.sendArgs(1_000, 601_400, '/work/shop'), ['send', '--agent', 'pi', '--seconds', '600', '--cwd', '/work/shop']);
  assert.deepEqual(mod.sendArgs(1_000, 2_000, undefined), ['send', '--agent', 'pi', '--seconds', '1']);
  assert.equal(mod.sendArgs(undefined, 2_000, '/x'), null);
  assert.equal(mod.sendArgs(5_000, 2_000, '/x'), null, 'a clock that went back reports nothing');
});

test('tui and rpc sessions report a settled run once; print and json never do', async (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'pi-notify-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const bin = join(dir, 'megai-notify');
  writeFileSync(bin, '#!/bin/sh\n');
  for (const [mode, expected] of [['tui', 1], ['rpc', 1], ['print', 0], ['json', 0], [undefined, 0]]) {
    const s = load(mode, bin);
    await s.h.session_start({}, s.ctx);
    await s.h.before_agent_start({}, s.ctx);
    await s.h.before_agent_start({}, s.ctx); // a continuation keeps the first start
    await s.h.agent_settled({}, s.ctx);
    await s.h.agent_settled({}, s.ctx); // no run in between: nothing to report
    assert.equal(s.calls.length, expected, String(mode));
    if (expected) {
      assert.equal(s.calls[0][0], bin);
      assert.deepEqual(s.calls[0][1].slice(0, 4), ['send', '--agent', 'pi', '--seconds']);
      assert.deepEqual(s.calls[0][1].slice(5), ['--cwd', '/work/shop']);
    }
  }
});

test('a missing megai-notify or a failing launch never breaks settlement', async () => {
  const missing = load('rpc', '/nonexistent/megai-notify');
  await missing.h.session_start({}, missing.ctx);
  await missing.h.before_agent_start({}, missing.ctx);
  await missing.h.agent_settled({}, missing.ctx);
  assert.equal(missing.calls.length, 0);

  const h = {};
  mod.default({ on: (e, f) => (h[e] = f) }, () => { throw new Error('spawn failed'); }, EXT);
  await h.session_start({}, { mode: 'rpc' });
  await h.before_agent_start({}, {});
  await assert.doesNotReject(h.agent_settled({}, {}));
});

test('a run whose last reply asks a question sends an ask at any length (megai#1796)', async (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'pi-notify-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const bin = join(dir, 'megai-notify');
  writeFileSync(bin, '#!/bin/sh\n');
  const s = load('tui', bin);
  await s.h.session_start({}, s.ctx);
  await s.h.before_agent_start({}, s.ctx);
  await s.h.message_end({ message: { role: 'assistant', content: [{ type: 'text', text: 'Tayyor.\n\nQaysi variantni olamiz?' }] } }, s.ctx);
  await s.h.agent_settled({}, s.ctx);
  assert.deepEqual(s.calls[0][1].slice(0, 5), ['send', '--agent', 'pi', '--kind', 'ask']);
  await s.h.before_agent_start({}, s.ctx);
  await s.h.message_end({ message: { role: 'assistant', content: [{ type: 'text', text: 'Hammasi tayyor.' }] } }, s.ctx);
  await s.h.agent_settled({}, s.ctx);
  assert.ok(!s.calls[1][1].includes('ask'), 'a plain answer stays a done report');
});
