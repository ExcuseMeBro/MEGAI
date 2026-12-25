import assert from 'node:assert/strict';
import { test } from 'node:test';
import { buildCatalog, matcher, namedSkills, rewriteRendered, trigger } from './lean-core.mjs';
import { check, sections, systemText } from './prompt-probe.mjs';

const skill = (name, description, base = '/s') => ({ name, description, filePath: `${base}/${name}/SKILL.md` });
const SKILLS = [
  skill('alpha', 'Use when alpha happens.'),
  skill('beta', 'Beta things.'),
  skill('perl-testing', 'Perl testing patterns.'),
  skill('perl-security', 'Perl security.'),
  skill('keep', 'Always relevant.'),
  { name: 'odd', description: 'Odd layout.', filePath: '/elsewhere/other-dir/SKILL.md' },
  { name: 'hidden', description: 'Only by command.', filePath: '/s/hidden/SKILL.md', disableModelInvocation: true },
];
const CONFIG = { full: ['keep'], nameOnly: ['perl-*', 'odd'], minSkills: 2 };

// What Pi renders for a skill (dist/core/skills.js formatSkillsForPrompt), written out by hand.
const entry = (name, description, base = '/s') =>
  `  <skill>\n    <name>${name}</name>\n    <description>${description}</description>\n    <location>${base}/${name}/SKILL.md</location>\n  </skill>\n`;
const RENDERED =
  'intro\n\n<skills>\nUse the read tool to load a skill.\n\n<available_skills>\n' +
  entry('alpha', 'Use when alpha happens.') +
  entry('beta', 'Beta things.') +
  entry('perl-testing', 'Perl testing patterns.') +
  entry('perl-security', 'Perl security.') +
  entry('keep', 'Always relevant.') +
  '  <skill>\n    <name>odd</name>\n    <description>Odd layout.</description>\n    <location>/elsewhere/other-dir/SKILL.md</location>\n  </skill>\n' +
  '</available_skills>\n</skills>\n\n<cwd>\n/tmp\n</cwd>\n\nappended by another extension';

test('trigger drops the boilerplate opener and cuts at a late word boundary', () => {
  assert.equal(trigger('Use when alpha happens.'), 'alpha happens.');
  assert.equal(trigger('one two three four five six', 15), 'one two three…');
});

test('matcher takes exact names and trailing-star prefixes', () => {
  const m = matcher(['perl-*', 'odd', '', 7]);
  assert.equal(m('perl-testing'), true);
  assert.equal(m('odd'), true);
  assert.equal(m('odder'), false);
  assert.equal(m('my-perl-thing'), false);
  assert.equal(matcher(undefined)('anything'), false);
});

test('catalog: full skills stay out, the rest get a line, nameOnly skills get only their name', () => {
  const catalog = buildCatalog(SKILLS, CONFIG);
  assert.deepEqual([...catalog.compact].sort(), ['alpha', 'beta', 'odd', 'perl-security', 'perl-testing']);
  assert.equal(
    catalog.section,
    [
      'More skills (same rules as available_skills: read the SKILL.md before acting when the task matches; one line each = name: trigger).',
      'Path: /s/<name>/SKILL.md',
      '- alpha: alpha happens.',
      '- beta: Beta things.',
      '- Same path, the name is the trigger: perl-security, perl-testing',
      'Path: as given after the name',
      // A nameOnly skill outside <base>/<name>/SKILL.md keeps its path, or it could not be loaded.
      '- odd (/elsewhere/other-dir/SKILL.md): Odd layout.',
    ].join('\n'),
  );
});

test('catalog: every model-visible skill is still named, hidden ones are not', () => {
  const { section } = buildCatalog(SKILLS, CONFIG);
  for (const name of ['alpha', 'beta', 'perl-testing', 'perl-security', 'odd']) assert.match(section, new RegExp(`\\b${name}\\b`));
  assert.doesNotMatch(section, /hidden/);
  assert.doesNotMatch(section, /\bkeep\b/);
});

test('catalog: too few compactable skills leaves the prompt alone', () => {
  assert.equal(buildCatalog(SKILLS, { ...CONFIG, minSkills: 6 }), null);
});

test('rendered prompt: compacted entries go, full ones stay, the catalog follows the skills section', () => {
  const catalog = buildCatalog(SKILLS, CONFIG);
  const out = rewriteRendered(RENDERED, catalog);
  assert.equal(
    out,
    'intro\n\n<skills>\nUse the read tool to load a skill.\n\n<available_skills>\n' +
      entry('keep', 'Always relevant.') +
      '</available_skills>\n</skills>\n\n<skill_catalog>\n' +
      catalog.section +
      '\n</skill_catalog>\n\n<cwd>\n/tmp\n</cwd>\n\nappended by another extension',
  );
});

test('rendered prompt: without the <skills> wrapper the catalog follows the list', () => {
  const catalog = buildCatalog(SKILLS, CONFIG);
  const out = rewriteRendered(RENDERED.replace('</available_skills>\n</skills>', '</available_skills>'), catalog);
  assert.ok(out.includes('</available_skills>\n\n<skill_catalog>\n'));
});

test('rendered prompt: left alone when it is not the shape Pi renders', () => {
  const catalog = buildCatalog(SKILLS, CONFIG);
  assert.equal(rewriteRendered('a custom prompt without a skill list', catalog), null);
  // one compacted skill is missing from the list
  assert.equal(rewriteRendered(RENDERED.replace(entry('beta', 'Beta things.'), ''), catalog), null);
  // already compacted
  assert.equal(rewriteRendered(rewriteRendered(RENDERED, catalog), catalog), null);
  // two skill lists: which one is Pi's is unknown
  assert.equal(rewriteRendered(`${RENDERED}\n<available_skills>\n</available_skills>`, catalog), null);
  assert.equal(rewriteRendered(RENDERED.replace('</available_skills>', ''), catalog), null);
  assert.equal(rewriteRendered(undefined, catalog), null);
  assert.equal(rewriteRendered(RENDERED, null), null);
});

test('rendered prompt: a description cannot end an entry early', () => {
  // Pi escapes < and > in descriptions, so "</skill>" inside one arrives as text.
  const skills = [skill('alpha', 'Mentions &lt;/skill&gt; and\n  more lines'), skill('beta', 'Beta things.'), skill('keep', 'Always.')];
  const catalog = buildCatalog(skills, { full: ['keep'], minSkills: 2 });
  const rendered =
    '<available_skills>\n' + entry('alpha', 'Mentions &lt;/skill&gt; and\n  more lines') + entry('beta', 'Beta things.') + entry('keep', 'Always.') + '</available_skills>';
  const out = rewriteRendered(rendered, catalog);
  assert.ok(out.startsWith('<available_skills>\n' + entry('keep', 'Always.') + '</available_skills>\n\n<skill_catalog>\n'));
});

test('probe: reads the system prompt from each payload shape', () => {
  assert.equal(systemText({ system: [{ type: 'text', text: 'a' }, { type: 'text', text: 'b' }] }), 'ab');
  assert.equal(systemText({ instructions: 'inst' }), 'inst');
  assert.equal(systemText({ messages: [{ role: 'system', content: 'sys' }, { role: 'user', content: 'hi' }] }), 'sys');
  assert.equal(systemText({ input: [{ role: 'developer', content: [{ type: 'input_text', text: 'dev' }] }] }), 'dev');
  assert.equal(systemText({}), '');
});

test('probe: section sizes and limits', () => {
  const good =
    '<tools>\n- ipython: run python\n</tools>\n\n<skills>\n<available_skills>\n  <skill>\n  </skill>\n</available_skills>\n</skills>\n\n<unharnessed>\nx\n</unharnessed>\n\n<skill_catalog>\ny\n</skill_catalog>';
  assert.deepEqual(sections('<rules>\nab\n</rules>\n\n<cwd>\n/tmp\n</cwd>'), [['rules', 19], ['cwd', 17]]);
  const limits = { maxChars: 1000, maxFull: 1 };
  assert.deepEqual(check(good, limits), []);
  assert.deepEqual(check(good.replace('<skill_catalog>', '<other>'), limits), ['no <skill_catalog> section: megai-lean-prompt did not run']);
  assert.deepEqual(check(good, { maxChars: 1000, maxFull: 0 }), ['1 skills listed in full (limit 0)']);
  assert.deepEqual(check('x'.repeat(11), { maxChars: 10, maxFull: 0 }), [
    'no <skill_catalog> section: megai-lean-prompt did not run',
    'system prompt is 11 chars (limit 10)',
  ]);
  assert.deepEqual(check(good.replace('<unharnessed>', '# Unharnessed'), limits), [
    'ipython is active but its instructions are not a prompt section (an extension forced the prompt)',
  ]);
  // without the ipython tool there is nothing to add
  assert.deepEqual(check(good.replace('<unharnessed>', '# Unharnessed').replace('- ipython:', '- read:'), limits), []);
});

test('probe: MCP needs a legacy list or an active codemode with listed MCP namespaces', () => {
  const catalog = '<skill_catalog>\n- example: skill\n</skill_catalog>';
  const tools = '<tools>\n- codemode: Run JavaScript\n</tools>';
  const namespace = '- mcp__test-one (connecting: waiting): Example';
  const header = 'Namespaces of tools scripts can call; a namespace is not a tool, api("<namespace>") shows its tools:';
  const modern = [tools, catalog, '<codemode>', header, namespace, '</codemode>'].join('\n');
  const limits = { maxChars: 1000, maxFull: 1, require: ['mcp_servers'] };
  assert.deepEqual(check(modern, limits), []);
  assert.deepEqual(check(modern.replace(namespace, '- local: Local\n' + namespace), limits), []);
  assert.deepEqual(check('<mcp_servers>\n- mcp__example (tool_search): Ready\n</mcp_servers>\n' + catalog, limits), []);
  assert.deepEqual(check(modern.replace(namespace, '- mcp__example: Ready'), limits), []);
  assert.deepEqual(check(modern.replace(namespace, '- mcp__example'), limits), []);
  assert.deepEqual(check('<mcp_servers>\n- example\n</mcp_servers>\n' + catalog, limits), []);
  for (const invalid of [
    modern.replace(tools, '- codemode: mention outside tools'),
    modern.replace(namespace, '- other: No MCP'),
    modern.replace(namespace, '- local: Local tools\n\nExamples:\n- mcp__demo: Example'),
    modern.replace(header, 'Examples:'),
    catalog + '\n<mcp_servers>\n- No servers configured\n</mcp_servers>',
    '<project_context>\n' + modern + '\n</project_context>\n' + catalog,
    modern.replace(namespace, 'Mention - mcp__example: not a namespace'),
    modern.replace(namespace, '- mcp__: empty server name'),
    modern.replace('</codemode>', ''),
    modern.replace('<codemode>', '<other>'),
    modern.replace(namespace, '') + '\n' + namespace,
    catalog + '\n<mcp_servers>\n\n</mcp_servers>',
    catalog + '\n<mcp_servers>\n- example',
  ]) assert.deepEqual(check(invalid, limits), ['no <mcp_servers> section']);
  assert.deepEqual(check(modern, { ...limits, require: ['mcp_servers', 'other'] }), ['no <other> section']);
});

test('named skills: full entries, catalog lines and name-only lists all count', () => {
  const catalog = buildCatalog(SKILLS, CONFIG);
  const out = rewriteRendered(RENDERED, catalog);
  assert.deepEqual([...namedSkills(out)].sort(), ['alpha', 'beta', 'keep', 'odd', 'perl-security', 'perl-testing']);
  // the uncompacted listing names the same skills
  assert.deepEqual([...namedSkills(RENDERED)].sort(), ['alpha', 'beta', 'keep', 'odd', 'perl-security', 'perl-testing']);
  assert.deepEqual([...namedSkills('no skills here')], []);
});

test('probe: a skill that is no longer named, or a required section that is absent, fails', () => {
  const prompt =
    'intro\n\n<skills>\n<available_skills>\n  <skill>\n    <name>keep</name>\n  </skill>\n</available_skills>\n</skills>\n\n' +
    '<skill_catalog>\nPath: /s/<name>/SKILL.md\n- alpha: alpha happens.\n- Same path, the name is the trigger: perl-testing\n</skill_catalog>\n\n<mcp_servers>\n- brokan\n</mcp_servers>';
  const limits = { maxChars: 1000, maxFull: 1 };
  assert.deepEqual(check(prompt, { ...limits, require: ['mcp_servers'], skills: ['keep', 'alpha', 'perl-testing'] }), []);
  assert.deepEqual(check(prompt, { ...limits, skills: ['keep', 'alpha', 'beta', 'perl-testing', 'perl-security'] }), [
    '2 skills are no longer named in the prompt: beta, perl-security',
  ]);
  assert.deepEqual(check(prompt.replace('<mcp_servers>', '<other>'), { ...limits, require: ['mcp_servers'] }), ['no <mcp_servers> section']);
  // a mention in running text is not a section
  assert.deepEqual(check(prompt.replace('\n<mcp_servers>\n', ' <mcp_servers> '), { ...limits, require: ['mcp_servers'] }), ['no <mcp_servers> section']);
});
