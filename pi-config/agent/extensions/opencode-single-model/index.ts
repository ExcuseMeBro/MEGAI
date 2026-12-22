import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';

// User rule (2026-12-01): opencode-go offers only this model. Its metadata comes
// from Pi's own catalog; KNOWN is used until that file has the model. Supplying
// `models` replaces the provider's whole list. Delete this directory to undo.
const ID = 'deepseek-v4.1-flash';
const KNOWN = {
  id: ID, name: 'DeepSeek V4.1 Flash 1214', api: 'openai-completions', type: 'chat',
  baseUrl: 'https://opencode.ai/inference/go/openai/v1', reasoning: true, input: ['text', 'image'],
  cost: { input: 0.15, output: 0.6, cacheRead: 0.003, cacheWrite: 0 }, contextWindow: 1000000, maxTokens: 384000,
  thinkingLevelMap: { off: null, minimal: null, low: 'low', medium: null, high: 'high', xhigh: null, max: 'max' },
  compat: {
    supportsStore: false, supportsStrictMode: true, maxTokensField: 'max_tokens',
    requiresReasoningContentOnAssistantMessages: true, thinkingFormat: 'deepseek',
  },
  inputLimits: { images: { resize: { maxWidth: 2000, maxHeight: 2000, maxBytes: 4718592, jpegQuality: 80 } } },
};

function model() {
  try {
    const store = JSON.parse(readFileSync(join(homedir(), '.pi/agent/models-store.json'), 'utf8'));
    const cached = store['opencode-go'].models.find((m: { id: string }) => m.id === ID);
    // Go updated the same ID in place. Keep newer catalog names when they arrive.
    if (cached?.name === 'DeepSeek V4.1 Flash 1017') return { ...cached, name: KNOWN.name };
    return cached ?? KNOWN;
  } catch {
    return KNOWN;
  }
}

export default function (pi: ExtensionAPI) {
  const { provider: _provider, ...entry } = model();
  pi.registerProvider('opencode-go', {
    baseUrl: entry.baseUrl, api: entry.api, apiKey: '$OPENCODE_API_KEY', models: [entry],
  } as never);
}
