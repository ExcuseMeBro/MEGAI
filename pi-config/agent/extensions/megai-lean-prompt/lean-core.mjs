// Compact skill catalog for Pi's system prompt. Pure functions, no I/O.
//
// Pi lists every skill as <skill><name/><description/><location/></skill> on every
// model request. With ~90 skills that is ~56k chars (~14k tokens) per turn, while
// sessions load only a handful. Frequently used skills keep their full entry; the
// rest become one short "name: trigger" line under a shared base directory, and
// skills whose name already says when to use them (config `nameOnly`) are listed by
// name alone. Every skill stays discoverable and loadable by path; nothing on disk
// changes.

export const SECTION = 'skill_catalog';
export const NAME_ONLY = '- Same path, the name is the trigger: ';

const BOILERPLATE = [
  /^this skill should be used when (?:the user )?(?:asks? (?:about|for|to)?|needs? to|needs|wants? to|wants|designs?|names?|is|has)?\s*/i,
  /^use (?:this skill )?(?:when|whenever|for|to)\s+/i,
  /^(?:mandatory prerequisite|important)[^.]*?[.:-]\s*/i,
];

/** Short routing trigger: drop boilerplate openers, keep the first ~limit chars. */
export function trigger(description, limit = 140) {
  let d = String(description ?? '').replace(/\s+/g, ' ').trim();
  for (const re of BOILERPLATE) d = d.replace(re, '');
  d = d.replace(/^["“]/, '"');
  if (d.length <= limit) return d;
  const cut = d.slice(0, limit);
  const at = cut.lastIndexOf(' ');
  return (at > limit * 0.6 ? cut.slice(0, at) : cut).replace(/[,;:—–-]+$/, '') + '…';
}

function dirOf(filePath) {
  const parts = String(filePath).split('/');
  return parts.length >= 3 ? parts.slice(0, -2).join('/') : '';
}

/** `nameOnly` patterns: an exact skill name, or a prefix ending in `*` (`perl-*`). */
export function matcher(patterns) {
  const exact = new Set();
  const prefixes = [];
  for (const p of patterns ?? []) {
    if (typeof p !== 'string' || !p) continue;
    if (p.endsWith('*')) prefixes.push(p.slice(0, -1));
    else exact.add(p);
  }
  return (name) => exact.has(name) || prefixes.some((p) => name.startsWith(p));
}

/**
 * @param {{name:string, description:string, filePath:string, disableModelInvocation?:boolean}[]} skills
 * @param {{ full?: string[], nameOnly?: string[], limit?: number, minSkills?: number }} config
 * @returns {{ compact: Set<string>, section: string } | null} null = leave the prompt alone
 */
export function buildCatalog(skills, config = {}) {
  const full = new Set(config.full ?? []);
  const visible = (skills ?? []).filter((s) => s && !s.disableModelInvocation && s.name && s.filePath);
  const rest = visible.filter((s) => !full.has(s.name));
  if (rest.length < (config.minSkills ?? 8)) return null;

  // Group by the directory that holds <name>/SKILL.md so paths are written once.
  const groups = new Map();
  for (const s of rest) {
    const base = dirOf(s.filePath);
    const conventional = s.filePath === `${base}/${s.name}/SKILL.md`;
    const key = conventional ? base : '';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(s);
  }

  const lines = [
    'More skills (same rules as available_skills: read the SKILL.md before acting when the task matches; one line each = name: trigger).',
  ];
  // A name-only skill needs the shared path line to stay loadable, so one outside the
  // <base>/<name>/SKILL.md layout keeps its normal line.
  const isNameOnly = matcher(config.nameOnly);
  for (const [base, list] of groups) {
    lines.push(base ? `Path: ${base}/<name>/SKILL.md` : 'Path: as given after the name');
    const names = [];
    for (const s of list.sort((a, b) => a.name.localeCompare(b.name))) {
      if (base && isNameOnly(s.name)) names.push(s.name);
      else lines.push(base ? `- ${s.name}: ${trigger(s.description, config.limit)}` : `- ${s.name} (${s.filePath}): ${trigger(s.description, config.limit)}`);
    }
    if (names.length) lines.push(NAME_ONLY + names.join(', '));
  }
  return { compact: new Set(rest.map((s) => s.name)), section: lines.join('\n') };
}

const ENTRY = /  <skill>\n    <name>([^<\n]*)<\/name>\n[\s\S]*?\n  <\/skill>\n/g;
const OPEN = '<available_skills>\n';
const CLOSE = '</available_skills>';

/**
 * The same compaction for a prompt that is already rendered: an extension that loaded
 * earlier returned `systemPrompt`, so Pi ignores the prompt options from then on.
 * Drops the compacted skills' entries from the <available_skills> block and puts the
 * catalog after it.
 * @param {string} prompt
 * @param {{ compact: Set<string>, section: string }} catalog
 * @returns {string | null} null = leave the prompt alone
 */
export function rewriteRendered(prompt, catalog) {
  if (typeof prompt !== 'string' || !catalog?.compact?.size) return null;
  if (prompt.includes(`<${SECTION}>`)) return null;
  const start = prompt.indexOf(OPEN);
  if (start < 0 || prompt.indexOf(OPEN, start + OPEN.length) >= 0) return null;
  const bodyStart = start + OPEN.length;
  const end = prompt.indexOf(CLOSE, bodyStart);
  if (end < 0) return null;
  let removed = 0;
  const body = prompt.slice(bodyStart, end).replace(ENTRY, (entry, name) => {
    if (!catalog.compact.has(name)) return entry;
    removed += 1;
    return '';
  });
  // Insert only when every compacted skill was found: a partial match means the block is
  // not in the shape Pi renders, and a half-rewritten list could hide a skill.
  if (removed !== catalog.compact.size) return null;
  let after = end + CLOSE.length;
  if (prompt.startsWith('\n</skills>', after)) after += '\n</skills>'.length;
  return `${prompt.slice(0, bodyStart)}${body}${prompt.slice(end, after)}\n\n<${SECTION}>\n${catalog.section}\n</${SECTION}>${prompt.slice(after)}`;
}

/** Skill names a rendered prompt still offers: full entries, catalog lines and name-only lists. */
export function namedSkills(prompt) {
  const names = new Set();
  const text = String(prompt ?? '');
  for (const m of text.matchAll(/^ {4}<name>([^<\n]*)<\/name>$/gm)) names.add(m[1]);
  const start = text.indexOf(`<${SECTION}>\n`);
  const end = text.indexOf(`\n</${SECTION}>`, start);
  if (start < 0 || end < 0) return names;
  for (const line of text.slice(start, end).split('\n')) {
    if (line.startsWith(NAME_ONLY)) for (const name of line.slice(NAME_ONLY.length).split(', ')) names.add(name);
    else {
      const m = /^- ([a-z0-9][a-z0-9._-]*)(?: \(|:)/.exec(line);
      if (m) names.add(m[1]);
    }
  }
  return names;
}
