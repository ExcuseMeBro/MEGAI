import { appendFileSync, closeSync, constants, fstatSync, mkdirSync, openSync, readFileSync, readSync, renameSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';
import { classify, createFileStore, createHealth, streamErrorStatus, retryAfterFromMessage, currentTier, decide, fallbackFor, tierTarget, validateConfig } from './router-core.mjs';

// megai-model-router: picks the session model per prompt (see README.md).
// Hard off for the whole process when the model came from the command line
// (--model/--provider: Factory workers, reviewers, benchmarks, delegates), with
// MEGAI_MODEL_ROUTER=0, or in a Factory preparation worker; /route cannot turn it on
// there. Soft off after the user picks a model or thinking level (/route auto resumes).
// Factory and the router exclude each other: the router never switches while Factory
// is busy, and Factory waits for a router switch in flight before it starts.
const TYPE = 'megai-router';
const FACTORY_BUSY = Symbol.for('megai.factory.busy');
const ROUTER_SWITCHING = Symbol.for('megai.router.switching');
const FACTORY_TEXT = /^(?:factory\b|brokandagi |brokanni kuzatib)/i;
const AGENT = join(homedir(), '.pi/agent');
const LOG = join(AGENT, 'logs/model-router.jsonl');
const IMAGE_TOKENS = 2000; // rough per-image budget for the context-fit check
type Target = { tier: string; provider: string; id: string; thinking?: string };
type Mode = 'auto' | 'off' | 'manual' | 'pinned';

// MEGAI_ROUTER_CONFIG overrides the config.json next to this file (tests use it to stay hermetic).
function loadConfig() {
  try {
    const file = process.env.MEGAI_ROUTER_CONFIG || join(dirname(fileURLToPath(import.meta.url)), 'config.json');
    return validateConfig(JSON.parse(readFileSync(file, 'utf8')));
  } catch {
    return validateConfig(undefined);
  }
}

function hardOff(): string | null {
  if (['0', 'off', 'false'].includes(String(process.env.MEGAI_MODEL_ROUTER ?? '').toLowerCase())) return 'MEGAI_MODEL_ROUTER=0';
  if (process.env.MEGAI_FACTORY_PREP_WORKER === '1') return 'Factory worker';
  const args = process.argv.slice(2);
  if (args.some(a => /^--(?:model|models|provider)(?:=|$)/.test(a))) {
    return 'model given on the command line';
  }
  return null;
}

// Prompt templates and skill commands expand after the input hook; count their size too.
// The file comes from Pi's own command list (only templates Pi loaded, trusted project ones included).
const MAX_TEMPLATE_READ = 1_000_000;
const UNREADABLE_EXPANSION_CHARS = 80_000; // ~20K tokens for a loaded template whose file cannot be read now
const OVERSIZED_COPIES = 16; // substitutions assumed in a template too big to inspect
// Pi's substitutions: $1, $@, $ARGUMENTS and ${1:-x}, ${@:N}, ${ARGUMENTS:-x} ...
const SUBSTITUTION = /\$\{(?:\d+|@|ARGUMENTS)(?::-[^}]*|:\d+(?::\d+)?)?\}|\$(?:\d+|@|ARGUMENTS)/g; // exact forms only

// A regular file only (never a FIFO or device that could block the event loop), at most `limit` bytes.
function readRegular(file: string, limit: number): { size: number; text?: string } | null {
  let fd: number | undefined;
  try {
    fd = openSync(file, constants.O_RDONLY | constants.O_NONBLOCK);
    const st = fstatSync(fd);
    if (!st.isFile()) return null;
    if (st.size > limit) return { size: st.size };
    const buf = Buffer.alloc(st.size);
    const n = readSync(fd, buf, 0, st.size, 0);
    return { size: st.size, text: buf.subarray(0, n).toString('utf8') };
  } catch {
    return null;
  } finally {
    if (fd !== undefined) try { closeSync(fd); } catch { /* closed */ }
  }
}

function expansionChars(text: string, commands: any[]) {
  const m = /^\/((?:skill:)?[a-z0-9][a-z0-9_.:-]*)(?=\s|$)/i.exec(text.trim());
  if (!m) return 0;
  const command = commands.find(c => c?.name === m[1] && (c.source === 'prompt' || c.source === 'skill'));
  const file = command?.sourceInfo?.path;
  if (!file) return 0; // an extension command or plain text: nothing expands
  const args = text.trim().length - m[0].length;
  const info = readRegular(file, command.source === 'skill' ? 0 : MAX_TEMPLATE_READ);
  if (!info) return UNREADABLE_EXPANSION_CHARS; // Pi may still expand its cached copy
  if (command.source === 'skill') return info.size; // a skill appends the arguments once (already counted)
  // Each substitution may repeat the whole argument text.
  const copies = info.text === undefined ? OVERSIZED_COPIES : (info.text.match(SUBSTITUTION)?.length ?? 0);
  return info.size + args * copies;
}

// Pi's saved per-model thinking levels: switching to such a model sets that level itself.
function savedThinking(): Record<string, string> {
  try { return JSON.parse(readFileSync(join(AGENT, 'settings.json'), 'utf8')).modelThinkingLevels ?? {}; } catch { return {}; }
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
  // Provider cooldowns shared by all sessions (provider -> until only); MEGAI_ROUTER_STATE_DIR moves it for tests.
  const stateDir = process.env.MEGAI_ROUTER_STATE_DIR || join(AGENT, 'state');
  const health = createHealth(config, () => Date.now(), createFileStore(join(stateDir, 'megai-router-health.json')));
  const hard = hardOff();
  let mode: Mode = hard ? 'off' : 'auto';
  // The router's own switch in flight: which events it expects, and whether the user acted meanwhile.
  let own: { phase: 'model' | 'thinking'; model: string; clamps: number; saved?: string; thinking?: string;
    external: boolean; userModel?: any; userThinking?: string } | undefined;
  let busySwitch = false;          // one router switch at a time
  let requestProvider: string | undefined;
  let httpFailed = false; // this request's failure is already recorded from its HTTP status
  let last = '';

  const key = (m: any) => (m ? `${m.provider}/${m.id}` : '');
  const commandList = () => { try { return pi.getCommands?.() ?? []; } catch { return []; } };
  const current = (ctx: any) => ctx.model ? { provider: ctx.model.provider, id: ctx.model.id, thinking: pi.getThinkingLevel() } : undefined;
  const factoryBusy = () => {
    const busy = (globalThis as any)[FACTORY_BUSY];
    try { return typeof busy === 'function' && Boolean(busy()); } catch { return true; }
  };
  const state = (ctx: any, incomingTokens = 0) => ({
    current: current(ctx), contextTokens: ctx.getContextUsage?.()?.tokens ?? 0, incomingTokens,
    windowOf: (p: string, i: string) => ctx.modelRegistry?.find(p, i)?.contextWindow,
    healthy: (p: string) => health.healthy(p),
  });
  const status = (ctx: any) => {
    const c = current(ctx);
    const tier = c ? currentTier(config, c) : null;
    ctx.ui?.setStatus?.(TYPE, mode === 'auto' ? `route ${tier ?? 'custom'}` : `route ${mode}`);
  };
  const manual = (ctx: any) => {
    if (hard || (mode !== 'auto' && mode !== 'pinned')) return;
    mode = 'manual';
    log({ cause: 'manual', applied: false, reason: 'user picked a model or thinking level' });
    ctx.ui?.notify?.('Router: you picked the model yourself, so automatic routing is off for this session (/route auto turns it back on).', 'info');
    status(ctx);
  };

  async function trySwitch(target: Target, ctx: any): Promise<'ok' | 'missing' | 'noauth' | 'error' | 'manual'> {
    const model = ctx.modelRegistry?.find(target.provider, target.id);
    if (!model) return 'missing';
    const from = current(ctx);
    // Pi clamps the thinking level when the new model does not support the current one.
    const map = model.thinkingLevelMap;
    const clamp = model.reasoning === false || Boolean(map && from?.thinking && map[from.thinking] == null);
    own = { phase: 'model', model: key(target), clamps: 0, external: false };
    try {
      if (!from || key(from) !== key(target)) {
        own.clamps = clamp ? 1 : 0;
        own.saved = savedThinking()[key(target)];
        let ok = false, failed = false;
        try { ok = await pi.setModel(model); } catch { failed = true; }
        if (!own.external && failed) return 'error';
        if (!own.external && !ok) return 'noauth';
      }
      if (own.external) {
        // The user picked during the switch: their choice wins over whatever the switch did (landed or failed).
        const userModel = own.userModel;
        // Restore the latest pick; a newer pick made during a restoration is restored next (bounded).
        for (let tries = 0, pick = userModel; pick && tries < 3 && key(current(ctx)) !== key(pick); tries++, pick = own.userModel) {
          own.model = key(pick); own.phase = 'model'; own.clamps = 1;
          try { await pi.setModel(pick); } catch { /* keep */ }
        }
        const userThinking = own.userThinking; // read after the awaits: the latest pick
        if (userThinking && pi.getThinkingLevel() !== userThinking) { own.phase = 'thinking'; own.thinking = userThinking; pi.setThinkingLevel(userThinking as any); }
        return 'manual';
      }
      if (target.thinking && pi.getThinkingLevel() !== target.thinking) {
        own.phase = 'thinking';
        own.thinking = target.thinking;
        pi.setThinkingLevel(target.thinking as any);
      }
      await new Promise(resolve => setImmediate(resolve)); // let Pi deliver the events of this switch
      if (own.external && own.userThinking && pi.getThinkingLevel() !== own.userThinking) {
        own.phase = 'thinking'; own.thinking = own.userThinking; pi.setThinkingLevel(own.userThinking as any);
      }
      return own.external ? 'manual' : 'ok';
    } finally {
      own = undefined;
    }
  }

  // The one switch boundary: hard-off, Factory busy, the Factory reservation and unavailable targets.
  async function apply(target: Target, ctx: any, reason: string, cause: string, incomingTokens = 0) {
    const from = current(ctx);
    if (hard) return false;
    if (busySwitch) {
      log({ cause, applied: false, reason: 'another switch in progress', to: key(target) });
      if (cause === 'command') ctx.ui?.notify?.('Router: a model switch is already in progress; try again in a moment.', 'warning');
      return false;
    }
    if (factoryBusy()) {
      log({ cause, applied: false, reason: 'Factory busy', to: key(target) });
      if (cause === 'command') ctx.ui?.notify?.('Router: Factory is working; the model stays until it is idle.', 'warning');
      return false;
    }
    busySwitch = true;
    let release!: () => void;
    const reservation = new Promise<void>(resolve => { release = resolve; });
    (globalThis as any)[ROUTER_SWITCHING] = reservation;
    try {
      let result = await trySwitch(target, ctx);
      if (result === 'manual') { manual(ctx); return false; }
      if (result !== 'ok') {
        health.markDown(target.provider);
        log({ cause, applied: false, error: result, to: key(target) });
        const alt = fallbackFor(config, target, state(ctx, incomingTokens));
        const second = alt ? await trySwitch(alt, ctx) : undefined;
        if (second === 'manual') { manual(ctx); return false; }
        if (!alt || second !== 'ok') {
          ctx.ui?.notify?.(`Router: ${key(target)} is not available (${result}); kept ${key(current(ctx))}.`, 'warning');
          return false;
        }
        reason = `${reason}; ${key(target)} ${result} -> ${alt.tier}`;
        target = alt;
      }
      const to = current(ctx);
      last = `${target.tier} → ${key(to)}:${to?.thinking} (${reason})`;
      log({ cause, applied: true, tier: target.tier, reason, from: from && `${key(from)}:${from.thinking}`, to: to && `${key(to)}:${to.thinking}` });
      ctx.ui?.notify?.(`Router: ${last}`, 'info');
      status(ctx);
      return true;
    } finally {
      if ((globalThis as any)[ROUTER_SWITCHING] === reservation) (globalThis as any)[ROUTER_SWITCHING] = undefined;
      busySwitch = false;
      release();
    }
  }

  pi.on('session_start', async (_event: any, ctx: any) => status(ctx));

  pi.on('input', async (event: any, ctx: any) => {
    try {
      if (hard || mode !== 'auto' || event.source === 'extension' || event.streamingBehavior || factoryBusy()) return;
      if (typeof ctx.isIdle === 'function' && !ctx.isIdle()) return; // a prompt during a run is not routed
      const text = String(event.text ?? '');
      if (FACTORY_TEXT.test(text.trim())) return;
      const cls = classify(text, config);
      const images = Array.isArray(event.images) ? event.images.length : 0;
      const incoming = Math.ceil((text.length + expansionChars(text, commandList())) / 4) + images * IMAGE_TOKENS;
      const d = decide(cls, state(ctx, incoming), config);
      if (!d.target) {
        log({ cause: 'prompt', applied: false, tier: cls.tier, reasons: cls.reasons, reason: d.reason });
        return;
      }
      await apply(d.target, ctx, d.reason, 'prompt', incoming);
    } catch {
      return; // fail open: the prompt runs on the current model
    }
  });

  pi.on('before_provider_request', (_event: any, ctx: any) => { requestProvider = ctx.model?.provider; httpFailed = false; });
  pi.on('after_provider_response', (event: any, ctx: any) => {
    const provider = requestProvider ?? ctx.model?.provider; // the provider that sent this request
    requestProvider = undefined;
    if (!(event.status >= 400)) { httpFailed = false; return; } // a retry got through; success counts at message_end
    httpFailed = true;
    const retry = Number(event.headers?.['retry-after']);
    if (health.record(provider, event.status, Number.isFinite(retry) ? retry : 0)) {
      log({ cause: 'health', provider, status: event.status, healthy: false });
    }
  });
  // WebSocket and SSE transports report quota/auth/outage in the stream, after an HTTP 200 or with no HTTP status.
  pi.on('message_end', (event: any, ctx: any) => {
    const m = event?.message;
    if (m?.role !== 'assistant') return;
    const provider = m.provider ?? ctx.model?.provider;
    if (m.stopReason === 'error') {
      if (httpFailed) { httpFailed = false; return; } // the same failure, already charged with its Retry-After
      const status = streamErrorStatus(m.errorMessage);
      if (status && health.record(provider, status, retryAfterFromMessage(m.errorMessage))) log({ cause: 'health', provider, status, stream: true, healthy: false });
    } else if (m.stopReason !== 'aborted') {
      health.record(provider, 200, 0);
    }
  });

  // A provider still failing when the run settles: move this session to the fallback tier.
  pi.on('agent_settled', async (_event: any, ctx: any) => {
    try {
      if (hard || mode !== 'auto') return;
      const c = current(ctx);
      if (!c || health.healthy(c.provider)) return;
      const tier = currentTier(config, c) ?? 'deep';
      const alt = fallbackFor(config, tierTarget(config, tier)!, state(ctx));
      if (!alt || alt.provider === c.provider) return;
      if (await apply(alt, ctx, `${c.provider} failing`, 'fallback')) {
        ctx.ui?.notify?.(`Router: ${c.provider} is failing (quota, auth or outage); this session now uses ${key(alt)}. Send your last message again if it did not finish.`, 'warning');
      }
    } catch { /* never block settling */ }
  });

  pi.on('model_select', (event: any, ctx: any) => {
    if (own) {
      if (key(event?.model) === own.model && event?.source !== 'cycle') return; // its own switch (a cycle is always the user)
      own.external = true; // the user (or another client) picked a model during the router's switch
      own.userModel = event?.model;
    }
    manual(ctx);
  });
  pi.on('thinking_level_select', (event: any, ctx: any) => {
    if (own) {
      if (own.phase === 'thinking' && event?.level === own.thinking) return;
      const committed = key(ctx.model) === own.model; // Pi sets ctx.model before its own thinking event
      if (committed && own.phase === 'model' && own.saved && event?.level === own.saved) return; // the saved per-model level
      if (committed && own.clamps > 0 && event?.level !== own.thinking) { own.clamps -= 1; return; } // Pi's clamp in setModel
      own.external = true;
      own.userThinking = event?.level;
    }
    manual(ctx);
  });

  pi.registerCommand('route', {
    description: 'Model router: status | auto | off | fast | deep | critical',
    handler: async (args: string, ctx: any) => {
      const arg = String(args ?? '').trim().toLowerCase();
      const c = current(ctx);
      if (hard && arg && arg !== 'status') {
        ctx.ui.notify(`Router: disabled for this process (${hard}); /route cannot change the model here.`, 'warning');
        return;
      }
      if (arg === 'auto') { mode = 'auto'; ctx.ui.notify('Router: automatic routing on.', 'info'); status(ctx); return; }
      if (arg === 'off') { mode = 'off'; ctx.ui.notify('Router: off; the model stays as it is.', 'info'); status(ctx); return; }
      const tier = tierTarget(config, arg);
      if (tier) {
        if (await apply(tier, ctx, 'pinned by /route', 'command')) mode = 'pinned';
        status(ctx);
        return;
      }
      const tiers = Object.entries(config.tiers).map(([k, v]: [string, any]) => `${k}=${v.model}:${v.thinking}`).join(', ');
      ctx.ui.notify(`Router ${hard ? `off (${hard})` : mode}; now ${key(c)}:${c?.thinking}; tiers ${tiers}; last: ${last || 'none'}`, 'info');
    },
  });
}
