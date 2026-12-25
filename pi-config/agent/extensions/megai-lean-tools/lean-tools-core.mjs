// Pure logic for megai-lean-tools (see README.md). No Pi imports, so node --test can load it.

export const HOOK_TOOL = 'megai_lean_tools';
export const SECTION = 'deferred_tools';

/**
 * What the loadout hook changes for one set of declared tool names.
 * Tools in `config.defer` are hidden from requests only while `codemode` is declared, since codemode scripts
 * are then their only route (hidden tools stay active, so `ctx.executeTool` still reaches them). The hook tool
 * itself is always hidden. `config.descriptions` replaces descriptions of declared, non-hidden tools.
 * @param {string[]} declared names of the active, declared tools
 * @param {{ defer?: string[], descriptions?: Record<string, string> }} config
 * @returns {{ hiddenDeclarations: string[], descriptions: Record<string, string> }}
 */
export function planLoadout(declared, config) {
  const names = new Set(declared);
  const hidden = [HOOK_TOOL].filter((name) => names.has(name));
  if (names.has('codemode')) {
    for (const name of config.defer ?? []) if (names.has(name) && name !== 'codemode') hidden.push(name);
  }
  const descriptions = {};
  for (const [name, text] of Object.entries(config.descriptions ?? {})) {
    if (names.has(name) && !hidden.includes(name) && typeof text === 'string' && text.trim()) descriptions[name] = text.trim();
  }
  return { hiddenDeclarations: hidden, descriptions };
}

/**
 * The prompt section naming the deferred tools that are hidden right now, one line each with the tool's snippet,
 * or null when none is hidden.
 * @param {string[]} hiddenTools `systemPromptOptions.hiddenTools`
 * @param {Record<string, string>} snippets `systemPromptOptions.toolSnippets`
 * @param {{ defer?: string[], notes?: string[] }} config
 */
export function deferredSection(hiddenTools, snippets, config) {
  const hidden = new Set(hiddenTools);
  const names = (config.defer ?? []).filter((name) => hidden.has(name));
  if (!names.length) return null;
  const lines = names.map((name) => `- ${name}: ${(snippets?.[name] ?? '').trim() || 'see api()'}`);
  const notes = (config.notes ?? []).map((note) => `- ${note}`);
  return [
    'Declared to the model only on demand, to keep requests small. Call them from a codemode script:',
    '`await tools.web_search({ queries: [...] })`; `api("web_search")` shows the parameters. They are not missing.',
    ...lines,
    ...notes,
  ].join('\n');
}

/**
 * A shorter <docs> section built from the paths in the rendered one, or null when they are not found.
 * @param {string} rendered the current system prompt
 */
export function shortDocs(rendered) {
  const body = /^<docs>\n([\s\S]*?)\n<\/docs>$/m.exec(rendered ?? '')?.[1];
  if (!body) return null;
  const path = (label) => new RegExp(`^- ${label}: (\\S+)`, 'm').exec(body)?.[1];
  const readme = path('Main documentation');
  const docs = path('Additional docs');
  const examples = path('Examples');
  if (!readme || !docs || !examples) return null;
  return [
    `Pi docs, only when the user asks about the harness itself (SDK, extensions, skills, themes, TUI, MCP, codemode): ${readme}, ${docs}/*.md, examples in ${examples}.`,
    'Before implementing harness changes, read the relevant docs and examples in full.',
  ].join('\n');
}
