import { appendFileSync, mkdirSync, readFileSync, renameSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';
import { DEFAULT_CONFIG, classify, createHealth, currentTier, decide, tierTarget } from './router-core.mjs';

// megai-model-router: picks the session model per prompt (see README.md).
// Off when the model was chosen on the command line (--model/--provider: Factory
// workers, reviewers, benchmarks, delegates), when the user picks a model with
// /model or Ctrl+P, or with MEGAI_MODEL_ROUTER=0. `/route` shows and changes it.
const TYPE = 'megai-router';
const FACTORY_BUSY = Symbol.for('megai.factory.busy');
const FACTORY_TEXT = /^(?:factory\b|brokandagi |brokanni kuzatib)/i;
const LOG = join(homedir(), '.pi/agent/logs/model-router.jsonl');
type Target = { tier: string; provider: string; id: string; thinking?: string };
type Mode = 'auto' | 'off' | 'manual' | 'cli' | 'pinned';

function loadConfig() {
  try {
    const here = dirname(fileURLToPath(import.meta.url));
    const user = JSON.parse(readFileSync(join(here, 'config.json'), 'utf8'));
    return { ...DEFAULT_CONFIG, ...user, tiers: { ...DEFAULT_CONFIG.tiers, ...(user.tiers ?? {}) },
      fallback: { ...DEFAULT_CONFIG.fallback, ...(user.fallback ?? {}) } };
  } catch {
    return DEFAULT_CONFIG;
  }
}

function cliPinned() {
  return process.argv.slice(2).some(a => a === '--model' || a === '--provider' || a.startsWith('--model=') || a.startsWith('--provider='));
}

// Metadata only: never the prompt text.
function log(entry: Record<string, unknown>) {
  try {
    mkdirSync(dirname(LOG), { recursive: true });
    try { if (statSync(LOG).size > 1_000_000) renameSync(LOG, `${LOG}.1`); } catch { /* first write */ }
    appendFileSync(LOG, `${JSON.stringify({ ts: new Date().toISOString(), pid: process.pid, ...entry })}\n`);
  } catch { /* logging never blocks a prompt */ }
}

export default function (pi: ExtensionAPI) {
  const config = loadConfig();
  const health = createHealth(config);
  const disabled = ['0', 'off', 'false'].includes(String(process.env.MEGAI_MODEL_ROUTER ?? '').toLowerCase()) ||
    process.env.MEGAI_FACTORY_PREP_WORKER === '1';
  let mode: Mode = disabled ? 'off' : cliPinned() ? 'cli' : 'auto';
  let ownUntil = 0; // model/thinking events before this time are the router's own switch
  let last = '';

  const current = (ctx: any) => ctx.model ? { provider: ctx.model.provider, id: ctx.model.id, thinking: pi.getThinkingLevel() } : undefined;
  const status = (ctx: any) => {
    const c = current(ctx);
    const tier = c ? currentTier(config, c) : null;
    ctx.ui?.setStatus?.(TYPE, mode === 'auto' ? `route ${tier ?? 'custom'}` : `route ${mode}`);
  };

  async function apply(target: Target, ctx: any, reason: string, cause: string) {
    const model = ctx.modelRegistry?.find(target.provider, target.id);
    const from = current(ctx);
    if (!model) {
      log({ cause, applied: false, error: 'model not in registry', to: `${target.provider}/${target.id}` });
      ctx.ui?.notify?.(`Router: ${target.provider}/${target.id} is not available; kept ${from?.provider}/${from?.id}.`, 'warning');
      return false;
    }
    ownUntil = Date.now() + 2000;
    if (!from || from.provider !== target.provider || from.id !== target.id) {
      if (!(await pi.setModel(model))) {
        health.record(target.provider, 401);
        log({ cause, applied: false, error: 'no auth', to: `${target.provider}/${target.id}` });
        ctx.ui?.notify?.(`Router: no login for ${target.provider}; kept ${from?.provider}/${from?.id}.`, 'warning');
        return false;
      }
    }
    if (target.thinking) pi.setThinkingLevel(target.thinking as any);
    ownUntil = Date.now() + 2000;
    const to = current(ctx);
    last = `${target.tier} → ${to?.provider}/${to?.id}:${to?.thinking} (${reason})`;
    log({ cause, applied: true, tier: target.tier, reason, from: from && `${from.provider}/${from.id}:${from.thinking}`, to: to && `${to.provider}/${to.id}:${to.thinking}` });
    ctx.ui?.notify?.(`Router: ${last}`, 'info');
    status(ctx);
    return true;
  }

  pi.on('session_start', async (_event: any, ctx: any) => status(ctx));

  pi.on('input', async (event: any, ctx: any) => {
    try {
      if (mode !== 'auto' || event.source === 'extension' || event.streamingBehavior) return;
      const busy = (globalThis as any)[FACTORY_BUSY];
      if (typeof busy === 'function' && busy()) return;
      const text = String(event.text ?? '');
      if (FACTORY_TEXT.test(text.trim())) return;
      const cls = classify(text, config);
      const usage = ctx.getContextUsage?.();
      const d = decide(cls, {
        current: current(ctx), contextTokens: usage?.tokens ?? 0,
        windowOf: (p: string, i: string) => ctx.modelRegistry?.find(p, i)?.contextWindow,
        healthy: (p: string) => health.healthy(p),
      }, config);
      if (!d.target) {
        log({ cause: 'prompt', applied: false, tier: cls.tier, reasons: cls.reasons, reason: d.reason });
        return;
      }
      await apply(d.target, ctx, d.reason, 'prompt');
    } catch {
      return; // fail open: the prompt runs on the current model
    }
  });

  pi.on('after_provider_response', (event: any, ctx: any) => {
    const provider = ctx.model?.provider;
    const retry = Number(event.headers?.['retry-after']);
    if (health.record(provider, event.status, Number.isFinite(retry) ? retry : 0)) {
      log({ cause: 'health', provider, status: event.status, healthy: false });
    }
  });

  // A failing provider: move this session to the fallback tier once the run settles.
  pi.on('agent_settled', async (_event: any, ctx: any) => {
    try {
      if (mode !== 'auto') return;
      const c = current(ctx);
      if (!c || health.healthy(c.provider)) return;
      const tier = currentTier(config, c) ?? 'deep';
      const alt = tierTarget(config, config.fallback?.[tier]);
      if (!alt || !health.healthy(alt.provider) || alt.provider === c.provider) return;
      if (await apply(alt, ctx, `${c.provider} failing`, 'fallback')) {
        ctx.ui?.notify?.(`Router: ${c.provider} is failing (quota, auth or outage); this session now uses ${alt.provider}/${alt.id}. Send your last message again if it did not finish.`, 'warning');
      }
    } catch { /* never block settling */ }
  });

  const manual = (ctx: any) => {
    if (Date.now() < ownUntil || mode !== 'auto') return;
    mode = 'manual';
    log({ cause: 'manual', applied: false, reason: 'user picked a model or thinking level' });
    ctx.ui?.notify?.('Router: you picked the model yourself, so automatic routing is off for this session (/route auto turns it back on).', 'info');
    status(ctx);
  };
  pi.on('model_select', (_event: any, ctx: any) => manual(ctx));
  pi.on('thinking_level_select', (_event: any, ctx: any) => manual(ctx));

  pi.registerCommand('route', {
    description: 'Model router: status | auto | off | fast | deep | critical',
    handler: async (args: string, ctx: any) => {
      const arg = String(args ?? '').trim().toLowerCase();
      if (arg === 'auto') { mode = 'auto'; ctx.ui.notify('Router: automatic routing on.', 'info'); status(ctx); return; }
      if (arg === 'off') { mode = 'off'; ctx.ui.notify('Router: off; the model stays as it is.', 'info'); status(ctx); return; }
      if (config.tiers[arg]) {
        mode = 'auto';
        if (await apply(tierTarget(config, arg)!, ctx, 'pinned by /route', 'command')) mode = 'pinned';
        status(ctx);
        return;
      }
      const c = current(ctx);
      const tiers = Object.entries(config.tiers).map(([k, v]: [string, any]) => `${k}=${v.model}:${v.thinking}`).join(', ');
      ctx.ui.notify(`Router ${mode}; now ${c?.provider}/${c?.id}:${c?.thinking}; tiers ${tiers}; last: ${last || 'none'}`, 'info');
    },
  });
}
