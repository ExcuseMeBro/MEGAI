// Pure routing logic for megai-model-router (no Pi imports, so node --test can load it).
// classify() reads only the user's own words; decide() picks a tier model or keeps the
// current one. Keeping is the default: a switch costs the prompt cache, so the router
// moves up whenever a task needs it and moves down only for clearly light requests.

import { randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync, renameSync, statSync, unlinkSync, writeFileSync } from 'node:fs';
import { dirname } from 'node:path';

export const RANK = { fast: 1, deep: 2, critical: 3 };

export const DEFAULT_CONFIG = {
  tiers: {
    fast: { model: 'opencode-go/deepseek-v4.1-flash', thinking: 'high' },
    deep: { model: 'openai-codex/gpt-6.2-sol', thinking: 'high' },
    critical: { model: 'openai-codex/gpt-6.2-sol', thinking: 'xhigh' },
  },
  // When a tier's provider is failing, use this tier instead.
  fallback: { fast: 'deep', deep: 'fast', critical: 'fast' },
  // Optional per tier: tiers.<name>.backups = [{ model, thinking }], tried in order when the tier's own
  // provider is in cooldown (quota, auth, outage) before the fallback tier is used.
  unhealthyMinutes: 10,
  contextHeadroom: 0.85,
  longPromptChars: 1500,
};

const HEAD_CHARS = 1200;
const W = String.raw`(?<![\p{L}\p{N}_])`; // start of a word (Unicode-aware)
const rx = (body) => new RegExp(`${W}(?:${body})`, 'iu');

// Each rule: id (logged), pattern on normalized text.
const CRITICAL = [
  ['stretch', /^\/stretch\b/],
  ['audit', rx(String.raw`/skill:security-audit|security[- ]audit|pen-?test|xavfsizlik audit|audit (?:qil|o'tkaz)|аудит безопасности`)],
  ['acceptance', rx(String.raw`formal acceptance|megai-acceptance|/skill:megai-acceptance`)],
  ['prove', rx(String.raw`invariant\w*|formally prove|isbotla\w*|100x|production data|prod(?:uction)? ma'lumot`)],
];
const PLANNING = rx(String.raw`plan(?:la|ini|ni)?\b|reja\w*|architect\w*|arxitektura\w*|spec(?:ification)?\b|strateg\w*|trade-?offs?|solishtir\w*|compare approaches|ideal|smart|eng yaxshi yechim|best (?:approach|way|solution)|qanday qilsak|qanday qilish kerak|how should (?:we|i)|loyihala\w*|design doc|/grill\b|/skill:grill\b`);
const BUILD = rx(String.raw`implement\w*|build\w*|creat\w*|add (?:a |an |the )?(?:new )?(?:feature|endpoint|screen|page|api|support|module|service|command)|new feature|from scratch|yangi\b|qo'sh\w*|yarat\w*|qur\b|qurib|ishlab chiq\w*|noldan|integrat\w*|ula\b|ulab|ulash\w*|connect\w*|сделай|добавь|создай|реализуй`);
const FEATURE = rx(String.raw`implement\w*|new (?:feature|command|endpoint|screen|page|api|module|service)|add (?:a |an |the )?(?:new )?(?:feature|endpoint|screen|page|api|support|module|service|command)|from scratch|yangi\b|yarat\w*|noldan|ishlab chiq\w*|сделай|создай|реализуй`);
const ACTION = rx(String.raw`fix\w*|chang\w*|updat\w*|refactor\w*|migrat\w*|deploy\w*|remov\w*|delet\w*|rewrit\w*|writ\w*|mak(?:e|ing)\b|tuzat\w*|o'zgartir\w*|yangila\w*|o'chir\w*|ko'chir\w*|sozla\w*|hal qil\w*|qil\b|qilib|qiling|bajar\w*|yoz\b|yozib|исправь|напиши|перепиши|обнови`);
const RISK = rx(String.raw`auth\w*|login|oauth|tokens?\b|permission\w*|roles?\b|ruxsat\w*|payment\w*|to'lov\w*|billing|invoice\w*|pul\b|money|wallet|nasiya|kredit\w*|credit\w*|secur\w*|xavfsiz\w*|vulnerab\w*|secrets?\b|crypt\w*|encrypt\w*|migration\w*|migratsiya\w*|schema\w*|database|ma'lumotlar bazasi|production|prod\b|release\w*|personal data|shaxsiy ma'lumot\w*|gdpr`);
const UI = rx(String.raw`ui\b|ux\b|dizayn\w*|design\w*|ekran\w*|screens?\b|sahifa\w*|layout\w*|component\w*|figma|css\b|animat\w*|landing|interfeys\w*|interface\w*|/skill:designer-me`);
const QUESTION = rx(String.raw`nima\b|nimaga|nega\b|qanday\b|qaysi\b|qayerda|qachon|nechta|kim\b|what\b|why\b|how\b|where\b|which\b|when\b|who\b|explain\w*|tushuntir\w*|haqida|aytib ber\w*|что\b|почему|как\b|где\b|объясни`);
const LIGHT = rx(String.raw`summar\w*|xulosa\w*|qisqacha|tarjima\w*|translat\w*|git (?:status|log|diff|show)|run (?:the )?tests?|testlarni (?:ishga tushir|yurgiz)\w*|typo\w*|renam\w*|format\w*|lint\w*|readme|docs?\b|hujjat\w*|/mdev\b|/prdev\b|/rwbrowser\b|/skill:caveman\w*`);
const BUGFIX = rx(String.raw`fix\w*|bug\w*|tuzat\w*|xato\w*|error\w*|ishlamay\w*|buzil\w*|crash\w*|failing|исправь|ошибк\w*`);
const FOLLOW_UP = /^(?:ha|xa|xo'p|xop|ok(?:ay)?|mayli|davom(?: et\w*)?|continue|go(?: on| ahead)?|yes|yep|sure|qil|bajar|ha,? (?:qil|bajar|davom\w*)|keyingisi|next|давай|да|продолжай)[.!\s]*$/iu;

/** Lowercase, unify apostrophes, drop fenced code and pasted blocks (they are data, not the request). */
export function normalize(text) {
  return String(text ?? '')
    .replace(/<pasted_content[\s\S]*?<\/pasted_content[^>]*>/gi, ' ')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/[‘’ʻʼ`ʻʼ]/g, "'")
    .toLowerCase()
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * Classify one user prompt.
 * Returns { tier: 'fast'|'deep'|'critical'|null, strong: boolean, followUp: boolean, reasons: string[] }.
 * tier null means "no signal": keep the current model.
 */
export function classify(text, config = DEFAULT_CONFIG) {
  const t = normalize(text);
  const out = (tier, reasons, strong = false, followUp = false) => ({ tier, strong, followUp, reasons });
  if (!t) return out(null, ['empty']);
  if (FOLLOW_UP.test(t)) return out(null, ['follow-up'], false, true);

  // Keywords are read from the head of the request: an unfenced paste after it (Pi expands
  // paste markers before extensions see the text) should not pick the tier.
  const head = t.slice(0, HEAD_CHARS);
  const critical = CRITICAL.filter(([, re]) => re.test(head)).map(([id]) => id);
  if (critical.length) return out('critical', critical);

  const has = { plan: PLANNING.test(head), build: BUILD.test(head), action: ACTION.test(head), risk: RISK.test(head),
    ui: UI.test(head), feature: FEATURE.test(head), question: QUESTION.test(head) || /\?\s*$/.test(head), light: LIGHT.test(head), bug: BUGFIX.test(head) };
  const acting = has.build || has.action || has.bug;
  const deep = [];
  if (has.plan) deep.push('planning');
  if (has.build) deep.push('build');
  if (has.risk && acting) deep.push('risk');
  if (has.ui && acting) deep.push('ui');
  if (acting && t.length >= (config.longPromptChars ?? DEFAULT_CONFIG.longPromptChars)) deep.push('long-spec');
  // A plain bugfix outside risky/UI code is bounded work: the fast tier handles it (benchmark/pi-routing).
  if (deep.length && !(deep.length === 1 && deep[0] === 'build' && has.bug && !has.feature)) {
    return out('deep', deep);
  }
  // Strongly light only when nothing else is asked: "update the README and rewrite the parser" is not.
  if (has.light) return out('fast', ['light-op'], !acting);
  if (has.question && !acting) return out('fast', ['question'], true);
  if (has.bug || has.action) return out('fast', [has.bug ? 'bugfix' : 'edit']);
  return out(null, ['no-signal']);
}

const parse = (spec) => {
  const i = spec.indexOf('/');
  return { provider: spec.slice(0, i), id: spec.slice(i + 1) };
};

/** Merge a user config over the defaults, keeping only valid entries. */
export function validateConfig(user) {
  const out = { ...DEFAULT_CONFIG, tiers: { ...DEFAULT_CONFIG.tiers }, fallback: { ...DEFAULT_CONFIG.fallback } };
  if (!user || typeof user !== 'object') return out;
  const LEVELS = ['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'];
  for (const name of Object.keys(DEFAULT_CONFIG.tiers)) {
    const t = Object.hasOwn(user.tiers ?? {}, name) ? user.tiers[name] : undefined;
    if (t && typeof t.model === 'string' && /^[^/\s]+\/\S+$/.test(t.model) && (t.thinking === undefined || LEVELS.includes(t.thinking))) {
      const okModel = (b) => b && typeof b.model === 'string' && /^[^/\s]+\/\S+$/.test(b.model) && (b.thinking === undefined || LEVELS.includes(b.thinking));
      const backups = Array.isArray(t.backups) ? t.backups.filter(okModel).slice(0, 6).map((b) => ({ model: b.model, thinking: b.thinking })) : [];
      out.tiers[name] = backups.length ? { model: t.model, thinking: t.thinking, backups } : { model: t.model, thinking: t.thinking };
    }
  }
  for (const name of Object.keys(DEFAULT_CONFIG.fallback)) {
    const f = Object.hasOwn(user.fallback ?? {}, name) ? user.fallback[name] : undefined;
    if (typeof f === 'string' && Object.hasOwn(out.tiers, f)) out.fallback[name] = f;
  }
  const num = (v, lo, hi, d) => (typeof v === 'number' && Number.isFinite(v) && v >= lo && v <= hi ? v : d);
  out.unhealthyMinutes = num(user.unhealthyMinutes, 1, 120, DEFAULT_CONFIG.unhealthyMinutes);
  out.contextHeadroom = num(user.contextHeadroom, 0.3, 1, DEFAULT_CONFIG.contextHeadroom);
  out.longPromptChars = num(user.longPromptChars, 200, 100_000, DEFAULT_CONFIG.longPromptChars);
  return out;
}

/** A tier's model and its backups, in order. */
export function tierCandidates(config, tier) {
  const t = tier && Object.hasOwn(config.tiers ?? {}, tier) ? config.tiers[tier] : undefined;
  if (!t) return [];
  return [t, ...(t.backups ?? [])].map((m) => ({ tier, ...parse(m.model), thinking: m.thinking }));
}

/** The tier's target: its own model, or with healthy() given, the first candidate whose provider is healthy. */
export function tierTarget(config, tier, healthy) {
  const all = tierCandidates(config, tier);
  return (healthy && all.find((t) => healthy(t.provider))) || all[0] || null;
}

/** Which tier the current model/thinking corresponds to, or null. */
export function currentTier(config, current) {
  if (!current) return null;
  const matches = Object.keys(config.tiers ?? {}).flatMap((k) => tierCandidates(config, k))
    .filter((t) => t.provider === current.provider && t.id === current.id);
  if (!matches.length) return null;
  const exact = matches.filter((t) => t.thinking === current.thinking);
  return (exact.length ? exact : matches).sort((a, b) => RANK[a.tier] - RANK[b.tier])[0].tier;
}

/** Does the conversation (plus the incoming prompt) fit the model's window with headroom? */
export function fitsWindow(config, model, tokens, windowOf) {
  const w = windowOf?.(model.provider, model.id);
  return !w || tokens <= w * (config.contextHeadroom ?? DEFAULT_CONFIG.contextHeadroom);
}

function biggestFitting(config, tokens, windowOf, healthy) {
  return Object.keys(config.tiers).flatMap((k) => tierCandidates(config, k))
    .filter((t) => healthy(t.provider) && fitsWindow(config, t, tokens, windowOf))
    .sort((a, b) => (windowOf?.(b.provider, b.id) ?? 0) - (windowOf?.(a.provider, a.id) ?? 0) || RANK[b.tier] - RANK[a.tier])[0];
}

const same = (c, t) => c && c.provider === t.provider && c.id === t.id && (!t.thinking || c.thinking === t.thinking);

/**
 * Decide the switch for a classification.
 * state: { current: {provider,id,thinking}, contextTokens?, incomingTokens?, windowOf(provider,id) -> number|undefined,
 *          healthy(provider) -> boolean }
 * Returns { target, reason } or { target: null, reason }.
 */
export function decide(cls, state, config = DEFAULT_CONFIG) {
  const healthy = state.healthy ?? (() => true);
  const tokens = (state.contextTokens ?? 0) + (state.incomingTokens ?? 0);
  const nowTier = currentTier(config, state.current);
  const keep = !cls.tier ? (cls.followUp ? 'follow-up keeps model' : 'no signal')
    : nowTier && RANK[cls.tier] < RANK[nowTier] && !cls.strong ? `stay ${nowTier}: not clearly light` : null;
  if (keep) {
    // Keeping is overridden only when the current model no longer fits or its provider is in cooldown.
    const c = state.current;
    const fits = !c || fitsWindow(config, c, tokens, state.windowOf);
    const ok = !c || healthy(c.provider);
    if (fits && ok) return { target: null, reason: keep };
    const own = nowTier && fallbackFor(config, tierTarget(config, nowTier), state);
    const alt = !ok && own ? own : biggestFitting(config, tokens, state.windowOf, healthy);
    if (!alt) return { target: null, reason: ok ? 'context too large for every tier' : `${c.provider} failing, no healthy fallback` };
    if (same(c, alt)) return { target: null, reason: `already ${alt.tier}` };
    return { target: alt, reason: `${keep}; ${ok ? `context ${tokens} tokens` : `${c.provider} in cooldown`} -> ${alt.tier}` };
  }
  let target = tierTarget(config, cls.tier, healthy);
  let reason = `${cls.tier}: ${cls.reasons.join(',')}`;
  const own = tierTarget(config, cls.tier);
  if (healthy(target.provider) && target.provider !== own.provider) reason += `; ${own.provider} failing -> backup ${target.provider}/${target.id}`;
  if (!healthy(target.provider)) {
    const alt = tierTarget(config, config.fallback?.[cls.tier], healthy);
    if (!alt || !healthy(alt.provider)) return { target: null, reason: `${target.provider} failing, no healthy fallback` };
    target = alt;
    reason += `; ${cls.tier} provider failing -> ${alt.tier}`;
  }
  if (!fitsWindow(config, target, tokens, state.windowOf)) {
    const big = biggestFitting(config, tokens, state.windowOf, healthy);
    if (!big) return { target: null, reason: 'context too large for every tier' };
    target = big;
    reason += `; context ${tokens} tokens -> ${big.tier}`;
  }
  if (same(state.current, target)) return { target: null, reason: `already ${target.tier}` };
  return { target, reason };
}

/**
 * Where to go when a target could not be used: the first healthy, fitting backup of the same tier on another
 * provider, else the fallback tier's first healthy, fitting candidate on another provider.
 */
export function fallbackFor(config, target, state) {
  const healthy = state.healthy ?? (() => true);
  const tokens = (state.contextTokens ?? 0) + (state.incomingTokens ?? 0);
  const usable = (t) => t.provider !== target.provider && healthy(t.provider) && fitsWindow(config, t, tokens, state.windowOf);
  return tierCandidates(config, target.tier).find(usable)
    ?? tierCandidates(config, config.fallback?.[target.tier]).find(usable)
    ?? null;
}

// Quota resets are hours or days away: a provider that says so stays in cooldown that long (capped at a week)
// instead of being re-tried every few minutes. Returns seconds, or 0.
export function retryAfterFromMessage(message) {
  const m = String(message ?? '').toLowerCase();
  const at = m.match(/(?:resets?|try again|retry|available again)\s+(?:in|after)\s+((?:\d+(?:\.\d+)?\s*(?:d|days?|h|hours?|hrs?|m|min(?:ute)?s?|s|sec(?:ond)?s?)\s*,?\s*(?:and\s*)?)+)/);
  if (!at) return 0;
  const unit = { d: 86400, h: 3600, m: 60, s: 1 };
  let sec = 0;
  for (const [, n, u] of at[1].matchAll(/(\d+(?:\.\d+)?)\s*(d|h|m|s)/g)) sec += Number(n) * unit[u];
  return Math.round(sec);
}

const QUOTA_CAP_MS = 7 * 24 * 3600_000;

const STORE_MAX_BYTES = 64 * 1024;

/** provider -> until (ms) from untrusted JSON: finite positive numbers only, no prototype keys. */
function cleanUntil(raw) {
  const out = Object.create(null);
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return out;
  for (const [k, v] of Object.entries(raw)) {
    if (k && k.length <= 200 && k !== '__proto__' && typeof v === 'number' && Number.isFinite(v) && v > 0) out[k] = v;
  }
  return out;
}

/**
 * Cooldowns shared by every Pi session through one JSON file ({ provider: untilMs }, nothing else).
 * load() re-reads only when the file changed; a missing, corrupt or odd file is empty. save() writes
 * atomically (temp + rename, 0600, directory 0700). Neither ever throws.
 */
export function createFileStore(file) {
  let stamp = '';
  let cache = cleanUntil(null);
  return {
    load() {
      try {
        const st = statSync(file);
        if (!st.isFile() || st.size > STORE_MAX_BYTES) { stamp = ''; cache = cleanUntil(null); return cache; }
        const s = `${st.ino}:${st.size}:${st.mtimeMs}`;
        if (s !== stamp) { cache = cleanUntil(JSON.parse(readFileSync(file, 'utf8'))); stamp = s; }
      } catch {
        stamp = ''; cache = cleanUntil(null);
      }
      return cache;
    },
    save(data) {
      const tmp = `${file}.${process.pid}.${randomBytes(4).toString('hex')}.tmp`;
      try {
        mkdirSync(dirname(file), { recursive: true, mode: 0o700 });
        writeFileSync(tmp, `${JSON.stringify(cleanUntil(data))}\n`, { mode: 0o600, flag: 'wx' });
        renameSync(tmp, file);
      } catch {
        try { unlinkSync(tmp); } catch { /* never created */ }
      }
    },
  };
}

/**
 * Provider health from HTTP statuses: auth/quota/rate errors at once, 5xx after 3 within 2 minutes.
 * With a store ({ load(), save(obj) }), cooldowns are shared: one recorded by any session is honoured
 * here, and a success here clears it for all. 5xx counts stay per session.
 */
export function createHealth(config = DEFAULT_CONFIG, now = () => Date.now(), store = undefined) {
  const until = new Map();
  const errors = new Map();
  const minutes = config.unhealthyMinutes ?? DEFAULT_CONFIG.unhealthyMinutes;
  const shared = () => { try { return store?.load() ?? {}; } catch { return {}; } };
  // Read-modify-write of the shared file; expired entries are dropped on every write.
  const update = (provider, value) => {
    if (!store) return;
    const t = now();
    const data = Object.create(null);
    for (const [k, v] of Object.entries(shared())) if (v > t) data[k] = v;
    if (value === undefined) delete data[provider]; else data[provider] = Math.max(value, data[provider] ?? 0);
    try { store.save(data); } catch { /* the in-memory cooldown still applies */ }
  };
  const down = (provider, value) => { until.set(provider, value); update(provider, value); };
  return {
    record(provider, status, retryAfterSec) {
      if (!provider || !status) return false;
      if (status < 400) { // a confirmed answer ends any cooldown, in every session
        errors.delete(provider);
        until.delete(provider);
        if (store && Object.hasOwn(shared(), provider)) update(provider, undefined);
        return false;
      }
      const t = now();
      if ([401, 402, 403, 429].includes(status)) {
        // A stated wait (Retry-After or "resets in 4h") is honoured up to a week; otherwise the short cooldown.
        const ms = retryAfterSec > 0 ? Math.min(retryAfterSec * 1000, QUOTA_CAP_MS) : minutes * 60_000;
        down(provider, t + ms);
        return true;
      }
      if (status >= 500) {
        const list = (errors.get(provider) ?? []).filter((x) => t - x < 120_000);
        list.push(t);
        errors.set(provider, list);
        if (list.length >= 3) { down(provider, t + minutes * 60_000); return true; }
      }
      return false;
    },
    markDown(provider) {
      if (provider) down(provider, now() + minutes * 60_000);
    },
    healthy(provider) {
      const u = Math.max(until.get(provider) ?? 0, store ? (shared()[provider] ?? 0) : 0);
      return !u || u <= now();
    },
  };
}

// A provider failure reported inside the stream (no HTTP error status): map it to the status it stands for.
export function streamErrorStatus(message) {
  const m = String(message ?? '');
  // Structured codes first (Codex: "Codex error: invalid_api_key"), prose as the fallback.
  if (/\b(?:rate_limit\w*|insufficient_quota|usage_limit\w*|quota_exceeded)\b/i.test(m)) return 429;
  if (/\b(?:invalid_api_key|unauthorized|authentication_error|permission_denied|token_expired|account_deactivated)\b/i.test(m)) return 401;
  if (/\b(?:server_error|overloaded\w*|service_unavailable|internal_error|api_error)\b/i.test(m)) return 503;
  if (/\b429\b|rate.?limit|too many requests|quota|usage limit|insufficient.?(?:quota|credit|balance)/i.test(m)) return 429;
  if (/\b402\b|payment required|billing|out of credits/i.test(m)) return 402;
  if (/\b40[13]\b|unauthori[sz]ed|forbidden|invalid (?:api )?key|authenticat\w* (?:failed|error|required)|token (?:expired|revoked)|login (?:expired|required)/i.test(m)) return 401;
  if (/\b5\d\d\b|overloaded|service unavailable|internal server error|bad gateway|upstream/i.test(m)) return 503;
  return 0;
}
