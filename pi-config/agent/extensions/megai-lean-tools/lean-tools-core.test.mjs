import assert from 'node:assert/strict';
import { test } from 'node:test';
import { HOOK_TOOL, deferredSection, planLoadout, shortDocs } from './lean-tools-core.mjs';

const CONFIG = { defer: ['web_search', 'codemode', 'absent'], descriptions: { acp_delegate: ' Short. ', web_search: 'x', bash: '  ' } };

test('defers only while codemode is declared, and always hides the hook tool', () => {
  const withCodemode = planLoadout([HOOK_TOOL, 'bash', 'web_search', 'codemode', 'acp_delegate'], CONFIG);
  assert.deepEqual(withCodemode.hiddenDeclarations, [HOOK_TOOL, 'web_search']);
  assert.deepEqual(withCodemode.descriptions, { acp_delegate: 'Short.' });
  const without = planLoadout([HOOK_TOOL, 'bash', 'web_search'], CONFIG);
  assert.deepEqual(without.hiddenDeclarations, [HOOK_TOOL]);
  assert.deepEqual(without.descriptions, { web_search: 'x' });
});

test('deferred section lists hidden deferred tools only', () => {
  assert.equal(deferredSection([], {}, CONFIG), null);
  const text = deferredSection(['web_search', 'bash'], { web_search: 'Web research.' }, { ...CONFIG, notes: ['n'] });
  assert.match(text, /^- web_search: Web research\.$/m);
  assert.match(text, /^- n$/m);
  assert.doesNotMatch(text, /bash/);
});

test('short docs keeps the three paths, or gives up', () => {
  const rendered = 'x\n<docs>\nPi documentation:\n- Main documentation: /p/README.md\n- Additional docs: /p/docs\n- Examples: /p/examples (extensions)\n- more\n</docs>\ny';
  const docs = shortDocs(rendered);
  for (const p of ['/p/README.md', '/p/docs/*.md', '/p/examples']) assert.ok(docs.includes(p));
  assert.equal(shortDocs('<docs>\nchanged layout\n</docs>'), null);
});
