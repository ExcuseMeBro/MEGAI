import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { Type } from '@earendil-works/pi-ai';
import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';
import { HOOK_TOOL, SECTION, deferredSection, planLoadout, shortDocs } from './lean-tools-core.mjs';

// Shrinks the tool declarations sent with every request (see README.md). Rarely used tools in
// config.json `defer` stay active and callable from codemode scripts, but their declarations are
// left out of requests while codemode is declared; a <deferred_tools> section names them.
// MEGAI_LEAN_TOOLS=0 disables it (read at startup).
function loadConfig() {
  try {
    return JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'config.json'), 'utf8'));
  } catch {
    return {};
  }
}

export default function (pi: ExtensionAPI) {
  if (String(process.env.MEGAI_LEAN_TOOLS ?? '') === '0') return;
  const config = loadConfig();
  // The loadout hook belongs to a tool, so this tool exists only to carry it. It hides its own
  // declaration and is model-only, so neither the model nor scripts can call it.
  pi.registerTool({
    name: HOOK_TOOL,
    label: HOOK_TOOL,
    description: 'Internal: trims tool declarations. Not callable.',
    parameters: Type.Object({}),
    exposure: 'model-only',
    prepareLoadout: (loadout: any) => {
      try {
        return planLoadout(loadout.declared.map((tool: any) => tool.name), config);
      } catch {
        return { hiddenDeclarations: [HOOK_TOOL] };
      }
    },
    async execute() {
      throw new Error(`${HOOK_TOOL} is internal.`);
    },
  } as any);

  pi.on('before_agent_start', (event: any) => {
    try {
      const opts = event?.systemPromptOptions;
      if (!opts || opts.forceSystemPrompt !== undefined) return;
      const sections = { ...(opts.sections ?? {}) };
      const deferred = deferredSection(opts.hiddenTools ?? [], opts.toolSnippets ?? {}, config);
      if (deferred) sections[SECTION] = deferred;
      const docs = shortDocs(event.systemPrompt);
      if (docs) sections.docs = docs;
      opts.sections = sections;
    } catch {
      return; // fail open: the default prompt stays
    }
  });
}
