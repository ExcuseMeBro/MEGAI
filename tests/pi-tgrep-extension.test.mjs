// Loads the real tgrep extension source with minimal Pi API stubs (Node type stripping).
import assert from 'node:assert/strict';
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import test from 'node:test';

const source = new URL('../pi-defaults/extensions/tgrep/', import.meta.url);

function stubPackage(root, name, body) {
  const dir = join(root, 'node_modules', ...name.split('/'));
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, 'package.json'), JSON.stringify({ name, type: 'module', main: 'index.js' }));
  writeFileSync(join(dir, 'index.js'), body);
}

async function loadTool(root) {
  mkdirSync(join(root, 'ext'));
  for (const file of ['index.ts', 'search-policy.mjs']) copyFileSync(new URL(file, source), join(root, 'ext', file));
  writeFileSync(join(root, 'package.json'), '{"type":"module"}');
  stubPackage(root, '@earendil-works/pi-ai',
    'const f = (o) => o; export const Type = { Object: f, Optional: f, String: f, Boolean: f, Integer: f };\n');
  stubPackage(root, '@earendil-works/pi-coding-agent',
    `export const defineTool = (t) => t;
    export function truncateHead(text, { maxLines, maxBytes }) {
      const lines = text.split('\\n').slice(0, maxLines);
      while (Buffer.byteLength(lines.join('\\n')) > maxBytes) lines.pop();
      const content = lines.join('\\n');
      return { content, truncated: content !== text };
    }`);
  const mod = await import(pathToFileURL(join(root, 'ext', 'index.ts')));
  let tool, hook;
  mod.default({ on: (_event, handler) => { hook = handler; }, registerTool: (t) => { tool = t; } });
  return { tool, hook };
}

// No executeTool: the tool must work without the `bash` tool (e.g. `--tools tgrep`).
const toolOnlyContext = (cwd) => ({ cwd });

async function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'megai-tgrep-fast-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const { tool } = await loadTool(root);
  const scope = join(root, 'scope');
  mkdirSync(scope);
  const run = (args, signal) => tool.execute('query', args, signal, undefined, toolOnlyContext(scope));
  return { root, scope, run };
}

test('diagnostic flood cannot hide a successful hit or silent clipping', async (t) => {
  const { root, scope, run } = await fixture(t);
  const original = process.env.PATH;
  t.after(() => { process.env.PATH = original; });
  process.env.PATH = root + ':' + original;
  writeFileSync(join(scope, 'sample'), 'Needle\n');
  const fake = join(root, 'tgrep');
  writeFileSync(fake, "#!/bin/sh\necho 'sample:1:Needle'\necho '" + 'warn\n'.repeat(405) + "' >&2\n", { mode: 0o700 });
  const result = await run({ pattern: 'Needle' });
  assert.ok(result.content[0].text.includes('sample:1:Needle'), 'missing successful search hit');
  assert.match(result.content[0].text, /diagnostics truncated/i);
  assert.equal(result.details.truncated, true);
  writeFileSync(fake, "#!/bin/sh\necho '" + 'x'.repeat(1200) + " root cause' >&2\nexit 2\n");
  const fallback = await run({ pattern: 'Needle' });
  assert.match(fallback.content[0].text, /root cause|diagnostics truncated/i);
  assert.match(fallback.content[0].text, /rg-fallback[\s\S]*sample:1:Needle/);
});

test('embedded newlines in matching names cannot invent additional results', async (t) => {
  const { scope, run } = await fixture(t);
  writeFileSync(join(scope, 'one\ntwo.ts'), 'Needle\n');
  for (const args of [{ glob: '*.ts' }, { pattern: 'Needle', paths_only: true }]) {
    const result = await run(args);
    assert.ok(result.content[0].text.includes('"./one\\ntwo.ts"'), result.content[0].text);
  }
});

test('index readiness uses the same deadline as search and fallback', async (t) => {
  const { root, run } = await fixture(t);
  const original = process.env.PATH;
  t.after(() => { process.env.PATH = original; });
  process.env.PATH = root + ':' + original;
  writeFileSync(join(root, 'tgrep'), '#!/bin/sh\necho "Indexing: complete"\n', { mode: 0o700 });
  const indexed = { pattern: 'x', index_path: join(root, 'my-index') };
  await assert.rejects(run({ ...indexed, index_path: 'x\nIndexing: complete\n' }), /multiline/);
  let now = 0;
  t.mock.method(performance, 'now', () => (now += 11000));
  await assert.rejects(run(indexed), /30 s limit/);
});

test('cancel during live search does not start a fallback or publish partial rows', async (t) => {
  const { root, run } = await fixture(t);
  const { existsSync } = await import('node:fs');
  const original = process.env.PATH;
  t.after(() => { process.env.PATH = original; });
  process.env.PATH = root;
  const { readFileSync, watch } = await import('node:fs');
  writeFileSync(join(root, 'tgrep'), `#!/bin/sh
echo partial
/bin/sh -c 'echo "$PPID $$" > "$PATH/pids"; /bin/mv "$PATH/pids" "$PATH/ready"; exec /bin/sleep 5'
exit 2
`, { mode: 0o700 });
  const ready = new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('missing readiness')), 3000);
    const watcher = watch(root, () => {
      if (existsSync(join(root, 'ready'))) resolve();
    });
    t.after(() => { clearTimeout(timer); watcher.close(); });
  });
  const marker = join(root, 'fallback');
  writeFileSync(join(root, 'rg'), '#!/bin/sh\n: > "$PATH/fallback"\n', { mode: 0o700 });
  const cancel = new AbortController();
  const pending = run({ pattern: 'needle' }, cancel.signal);
  try { await ready; } finally { cancel.abort(); }
  const start = performance.now();
  await assert.rejects(pending, /cancelled/);
  assert.ok(performance.now() - start < 2000, 'parent or descendant kept search pipes open');
  const pids = readFileSync(join(root, 'ready'), 'utf8').trim().split(' ');
  assert.equal(pids.length, 2);
  for (const pid of pids) {
    assert.match(pid, /^[1-9]\d*$/);
    try { process.kill(Number(pid), 0); }
    catch (error) { assert.equal(error.code, 'ESRCH'); continue; }
    // Some Linux init processes reap orphaned descendants asynchronously.
    const state = (await import('node:child_process')).spawnSync('/bin/ps',
      ['-o', 'stat=', '-p', pid], { encoding: 'utf8' });
    assert.ok(state.status === 1 || /^Z/.test(state.stdout.trim()), 'live process after cancellation');
  }
  assert.equal(existsSync(marker), false);
});

test('explicit index refuses misleading status and never mixes partial hits into fallback', async (t) => {
  const { root, scope, run } = await fixture(t);
  const before = process.env.PATH;
  t.after(() => { process.env.PATH = before; });
  process.env.PATH = root + ':' + before;
  const fake = join(root, 'tgrep');
  const indexed = { pattern: 'Needle', index_path: join(root, 'private index') };
  writeFileSync(join(scope, 'real'), 'Needle\n');
  const backend = (status, code) => writeFileSync(fake, `#!/bin/sh
if [ "$3" = status ]; then echo '${status}'; exit 0; fi
echo 'indexed:1:Needle'
exit ${code}
`, { mode: 0o700 });
  backend('Indexing: complete (stale)', 0);
  const stale = await run(indexed);
  assert.match(stale.content[0].text, /not ready[\s\S]*rg-fallback[\s\S]*real:1:Needle/);
  assert.doesNotMatch(stale.content[0].text, /indexed:1/);
  assert.equal(stale.details.indexed, false);
  backend('  Indexing: complete', 0);
  const ready = await run(indexed);
  assert.equal(ready.details.indexed, true);
  assert.match(ready.content[0].text, /explicit-index[\s\S]*indexed:1:Needle/);
  backend('Indexing: complete', 2);
  const partial = await run(indexed);
  assert.match(partial.content[0].text, /exit 2[\s\S]*real:1:Needle/);
  assert.doesNotMatch(partial.content[0].text, /indexed:1/);
  assert.equal(partial.details.indexed, false);
});

test('live discovery and rg fallback work with no shell on PATH', async (t) => {
  const { root, scope, run } = await fixture(t);
  const { execFileSync } = await import('node:child_process');
  const { symlinkSync, unlinkSync } = await import('node:fs');
  const bin = name => execFileSync('/bin/sh', ['-c', 'command -v "$1"', 'sh', name], { encoding: 'utf8' }).trim();
  for (const name of ['tgrep', 'rg']) symlinkSync(bin(name), join(root, name));
  const before = process.env.PATH;
  t.after(() => { process.env.PATH = before; });
  process.env.PATH = root;
  const pattern = "-literal '$(no)'";
  writeFileSync(join(scope, 'sample'), pattern + '\n');
  const direct = await run({ pattern });
  assert.equal(direct.isError, false);
  assert.ok(direct.content[0].text.includes('./sample:1:' + pattern));
  assert.match(direct.content[0].text, /backend=tgrep; mode=live-scan/);
  unlinkSync(join(root, 'tgrep'));
  const fallback = await run({ pattern, paths_only: true });
  assert.equal(fallback.isError, false);
  assert.match(fallback.content[0].text, /unavailable[\s\S]*backend=rg-fallback[\s\S]*\.\/sample\n/);
  assert.ok(!fallback.content[0].text.includes(pattern));
  unlinkSync(join(root, 'rg'));
  const failed = await run({ pattern });
  assert.equal(failed.isError, true);
  assert.match(failed.content[0].text, /not a zero-match result/);
});

test('paths only reports matching files without matching source', async (t) => {
  const { scope, run } = await fixture(t);
  writeFileSync(join(scope, 'a.ts'), 'matchOne secretData\nmatchTwo\n');
  writeFileSync(join(scope, 'b.ts'), 'other\n');
  writeFileSync(join(scope, 'c.rb'), 'matchThree\n');
  const names = await run({ pattern: 'match[A-Z]', regex: true, paths_only: true, glob: '*.ts' });
  assert.equal(names.isError, false);
  assert.deepEqual(names.content[0].text.split('\n').filter(s => s && !s.startsWith('[')), ['./a.ts']);
  await assert.rejects(run({ glob: '*', paths_only: true }), /requires a pattern/);
  assert.match((await run({ pattern: 'absent', paths_only: true })).content[0].text, /not proof of absence/);
});

test('shorten only the cwd prefix and preserve exact hits', async (t) => {
  const { scope, run } = await fixture(t);
  const path = join(scope, 'file with spaces.ts');
  const line = `// Needle ${scope}/src/read.ts:1:`;
  writeFileSync(path, line + '\n');
  const hit = await run({ pattern: 'Needle', path });
  assert.equal(hit.details.scope, path);
  assert.ok(hit.content[0].text.includes(`./file with spaces.ts:1:${line}\n`), hit.content[0].text);
  assert.ok((await run({ glob: '*.ts' })).content[0].text.includes('./file with spaces.ts\n'));
  const other = scope + '-other.ts';
  writeFileSync(other, 'Needle\n');
  assert.ok((await run({ pattern: 'Needle', path: other })).content[0].text.includes(other + ':1:Needle'));
  writeFileSync(path, 'fresh\n');
  assert.match((await run({ pattern: 'Needle' })).content[0].text, /no matches/);
});

test('tgrep tool live-scans without the bash tool, reports failures and missing scopes, and registers the grep guard', async () => {
  const root = mkdtempSync(join(tmpdir(), 'megai-tgrep-ext-'));
  try {
    const { tool, hook } = await loadTool(root);
    const scope = join(root, 'scope');
    mkdirSync(join(scope, 'src'), { recursive: true });
    writeFileSync(join(scope, 'src', 'a.ts'), 'export const needleValue = 1;\n');
    const ctx = toolOnlyContext(scope);

    const found = await tool.execute('1', { pattern: 'needleValue' }, undefined, undefined, ctx);
    assert.match(found.content[0].text, /src\/a\.ts:1:export const needleValue/);
    assert.match(found.content[0].text, /\[Discovery only:/);
    assert.equal(found.details.indexed, false);
    assert.equal(found.isError, false);
    assert.equal(found.details.exitCode, 0);

    const none = await tool.execute('1b', { pattern: 'absentNeedle' }, undefined, undefined, ctx);
    assert.equal(none.isError, false);
    assert.match(none.content[0].text, /no matches in searched coverage; not proof of absence/);

    const badRegex = await tool.execute('1c', { pattern: '(', regex: true }, undefined, undefined, ctx);
    assert.equal(badRegex.isError, true, 'an invalid regex is an error, never a zero-match result');
    assert.match(badRegex.content[0].text, /not a zero-match result/);

    const aborted = new AbortController(); aborted.abort();
    await assert.rejects(tool.execute('1d', { pattern: 'x' }, aborted.signal, undefined, ctx), /cancelled/);

    await assert.rejects(tool.execute('2', { pattern: 'x', path: 'missing/dir' }, undefined, undefined, ctx),
      /tgrep path not found: .*missing\/dir/);

    assert.equal(hook({ toolName: 'bash', input: { command: 'grep -rn foo ~' } })?.block, true);
    assert.equal(hook({ toolName: 'bash', input: { command: 'grep -n foo src/a.ts' } }), undefined);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
