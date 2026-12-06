import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { guardBroadSearch } from '../pi-defaults/extensions/tgrep/search-policy.mjs';

const bash = (command) => ({ toolName: 'bash', input: { command } });

test('Pi blocks common broad recursive grep before traversal, even with post-filter', () => {
  for (const command of [
    'grep -rl "config" ~/Documents ~/PROJECTS | grep -v node_modules',
    'grep -R -l config .',
    'grep --recursive --files-with-matches config "$HOME/PROJECTS"',
    'printf ready && grep -rn config /Users/example/PROJECTS',
  ]) {
    const decision = guardBroadSearch(bash(command));
    assert.equal(decision?.block, true, command);
    assert.match(decision.reason, /tgrep|scope/i, command);
  }
});

test('targeted grep, complete rg, other shell commands and non-bash tools remain unchanged', () => {
  for (const command of [
    'grep -rl config src', 'grep -rl config test/fixtures',
    'rg -n config .', 'rg -uuu config .', 'tgrep --no-index -n -F config src',
    'echo "grep -r config ~/PROJECTS"', 'grep -rn config /tmp/fixtures',
  ]) assert.equal(guardBroadSearch(bash(command)), undefined, command);
  assert.equal(guardBroadSearch({ toolName: 'read', input: { path: '~/PROJECTS' } }), undefined);
});

test('installed tgrep source registers the guard at the Pi tool-call boundary', () => {
  const source = readFileSync(new URL('../pi-defaults/extensions/tgrep/index.ts', import.meta.url), 'utf8');
  assert.match(source, /pi\.on\(["']tool_call["']/);
  assert.match(source, /guardBroadSearch\(event\)/);
  assert.doesNotMatch(source, /user_bash|setActiveTools|setModel/);
});

test('Claude/Codex tgrep-first policy turns away native search tools, recursive grep and plain rg', async () => {
  const { guardTgrepFirst } = await import('../pi-defaults/extensions/tgrep/search-policy.mjs');
  for (const tool of ['Grep', 'Glob']) {
    const decision = guardTgrepFirst({ toolName: tool, input: { pattern: 'x' } });
    assert.equal(decision?.block, true, tool);
    assert.match(decision.reason, /tgrep --no-index/, tool);
  }
  for (const command of [
    'grep -rn config src', 'grep -R config lib/', 'egrep --recursive x pkg', 'LC_ALL=C grep -rl x src',
    'rg -n config src', 'rg config', 'cd repo && rg --files', '/opt/homebrew/bin/rg -S x .',
    'printf hi | cat; rg x src', 'rg x src || true',
  ]) {
    const decision = guardTgrepFirst(bash(command));
    assert.equal(decision?.block, true, command);
    assert.match(decision.reason, /tgrep --no-index/, command);
  }
});

test('tgrep-first policy keeps tgrep, pipe filters, fallbacks, exhaustive rg and missing tgrep', async () => {
  const { guardTgrepFirst } = await import('../pi-defaults/extensions/tgrep/search-policy.mjs');
  for (const command of [
    'tgrep --no-index -nH --no-heading -S -m 5 -F -- config src',
    'tgrep --no-index -n x src || rg -n x src', 'tgrep --no-index -n x src 2>/dev/null || rg x src',
    'ps aux | rg node', 'git log --oneline | grep -i fix', 'ls | grep -r x',
    'rg -uuu config .', 'rg --hidden -n x src', 'rg --no-ignore-vcs x .', 'rg --version',
    'grep -n x file.txt', 'grep -c x a b', 'echo "rg x src"', 'cargo build', 'git grep -n x',
  ]) assert.equal(guardTgrepFirst(bash(command)), undefined, command);
  assert.equal(guardTgrepFirst(bash('rg -n x src'), { tgrepAvailable: false }), undefined);
  assert.equal(guardTgrepFirst(bash('grep -rn x src'), { tgrepAvailable: false }), undefined);
  // The broad-root guard still applies without tgrep.
  assert.equal(guardTgrepFirst(bash('grep -rl x ~/PROJECTS'), { tgrepAvailable: false })?.block, true);
  assert.equal(guardTgrepFirst({ toolName: 'Read', input: { file_path: '/tmp/x' } }), undefined);
});

test('Pi itself still registers only the broad-search guard', () => {
  const source = readFileSync(new URL('../pi-defaults/extensions/tgrep/index.ts', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /guardTgrepFirst/);
  assert.equal(readFileSync(new URL('../pi-defaults/extensions/tgrep/search-policy.mjs', import.meta.url), 'utf8'),
    readFileSync(new URL('../pi-config/agent/extensions/tgrep/search-policy.mjs', import.meta.url), 'utf8'));
});
