#!/usr/bin/env node
// Offline check of what Pi would send as the system prompt. Runs `pi -p` with a
// throwaway extension that captures the provider payload and exits before the request,
// so nothing is sent and nothing is billed. Fails when the skill catalog is missing,
// too many skills are listed in full, the prompt is over budget, a model-visible skill
// is no longer named, or a section named with --require is absent.
//
//   node prompt-probe.mjs [--max-chars 80000] [--max-full 12] [--require mcp_servers]... [-- <extra pi args>]
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { namedSkills } from './lean-core.mjs';

const DUMP = `
import { writeFileSync } from "node:fs";
export default function (pi) {
  // -e extensions load first, so this is the skill list before any extension hides entries.
  let skills = [];
  pi.on("before_agent_start", (event) => {
    skills = (event.systemPromptOptions?.skills ?? []).filter((s) => !s.disableModelInvocation).map((s) => s.name);
  });
  pi.on("before_provider_request", (event) => {
    writeFileSync(process.env.MEGAI_PROMPT_PROBE_OUT, JSON.stringify({ payload: event.payload, skills }));
    process.exit(0);
  });
}
`;

/** System prompt text from an Anthropic, OpenAI Responses or chat-completions payload. */
export function systemText(payload) {
  const flat = (v) => (typeof v === 'string' ? v : Array.isArray(v) ? v.map((c) => c?.text ?? '').join('') : '');
  if (payload?.system !== undefined) return flat(payload.system);
  if (payload?.instructions !== undefined) return flat(payload.instructions);
  const list = payload?.messages ?? payload?.input ?? [];
  return list.filter((m) => m?.role === 'system' || m?.role === 'developer').map((m) => flat(m.content)).join('\n');
}

/** Top-level <name>…</name> sections and their sizes, in prompt order. */
export function sections(text) {
  const out = [];
  for (const m of text.matchAll(/^<([a-z][a-z0-9_-]*)>\n/gm)) {
    const end = text.indexOf(`\n</${m[1]}>`, m.index);
    if (end > 0 && m[1] !== 'available_skills') out.push([m[1], end + m[1].length + 4 - m.index]);
  }
  return out;
}

// Pi 1.10 lists MCP servers as codemode namespaces. A codemode section
// alone can also describe non-MCP tools, so check the actual advertisement.
function advertisesMcp(text) {
  let active = false;
  let listed = false;
  for (const [, name, body] of text.matchAll(/^<([a-z][a-z0-9_-]*)>\n([\s\S]*?)^<\/\1>$/gm)) {
    if (name === 'mcp_servers' && /^- [\w.-]+(?: \((?:codemode|tool_search)\)(?=:|$)|$)/m.test(body)) return true;
    if (name === 'tools' && /^- codemode:/m.test(body)) active = true;
    if (name !== 'codemode') continue;
    const lines = body.split('\n');
    const header = lines.findIndex(line => line.startsWith('Namespaces of tools scripts can call;'));
    if (header < 0) continue;
    for (const line of lines.slice(header + 1)) {
      if (!line.startsWith('- ')) break;
      if (/^- mcp__[\w.-]+(?: \(connecting: .+?\))?(?=$|:)/.test(line)) listed = true;
    }
  }
  return active && listed;
}

/**
 * @param {string} text the system prompt
 * @param {{ maxChars: number, maxFull: number, require?: string[], skills?: string[] }} limits
 *   `require`: section names that must be present; `skills`: names that must still be offered
 * @returns {string[]} failures, empty when the prompt is within the limits
 */
export function check(text, { maxChars, maxFull, require = [], skills = [] }) {
  const failures = [];
  const full = (text.match(/^ {2}<skill>$/gm) ?? []).length;
  if (!text.includes('<skill_catalog>\n')) failures.push('no <skill_catalog> section: megai-lean-prompt did not run');
  if (full > maxFull) failures.push(`${full} skills listed in full (limit ${maxFull})`);
  if (text.length > maxChars) failures.push(`system prompt is ${text.length} chars (limit ${maxChars})`);
  // Pi's <tools> section has one "- name: snippet" line per active tool.
  if (/^- ipython:/m.test(text) && !text.includes('<unharnessed>\n')) {
    failures.push('ipython is active but its instructions are not a prompt section (an extension forced the prompt)');
  }
  for (const name of require) {
    const present = name === 'mcp_servers' ? advertisesMcp(text) : text.includes(`\n<${name}>\n`);
    if (!present) failures.push(`no <${name}> section`);
  }
  const named = namedSkills(text);
  const missing = skills.filter((name) => !named.has(name));
  if (missing.length) failures.push(`${missing.length} skills are no longer named in the prompt: ${missing.join(', ')}`);
  return failures;
}

function main(argv) {
  const limits = { maxChars: 80000, maxFull: 12, require: [], skills: [] };
  let extra = [];
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === '--') { extra = argv.slice(i + 1); break; }
    const n = Number(argv[i + 1]);
    if (argv[i] === '--max-chars' && Number.isFinite(n)) { limits.maxChars = n; i += 1; }
    else if (argv[i] === '--max-full' && Number.isFinite(n)) { limits.maxFull = n; i += 1; }
    else if (argv[i] === '--require' && /^[a-z][a-z0-9_-]*$/.test(argv[i + 1] ?? '')) { limits.require.push(argv[i + 1]); i += 1; }
    else { console.error(`unknown argument: ${argv[i]}`); return 2; }
  }
  const dir = mkdtempSync(join(tmpdir(), 'megai-prompt-probe-'));
  try {
    const ext = join(dir, 'dump.ts');
    const out = join(dir, 'payload.json');
    writeFileSync(ext, DUMP);
    const run = spawnSync('pi', ['-p', '--no-session', '--offline', '-e', ext, ...extra, 'prompt probe'], {
      cwd: dir,
      env: { ...process.env, MEGAI_PROMPT_PROBE_OUT: out },
      encoding: 'utf8',
      timeout: 120000,
    });
    if (!existsSync(out)) {
      console.error(`pi did not reach the provider request (exit ${run.status ?? run.signal}):\n${(run.stderr || run.stdout || '').slice(-800)}`);
      return 2;
    }
    const { payload, skills } = JSON.parse(readFileSync(out, 'utf8'));
    limits.skills = Array.isArray(skills) ? skills : [];
    const text = systemText(payload);
    for (const [name, size] of sections(text)) console.log(`${String(size).padStart(7)}  <${name}>`);
    console.log(`${String(text.length).padStart(7)}  system prompt (${payload.model ?? 'model unknown'}), ${limits.skills.length} model-visible skills`);
    const failures = check(text, limits);
    for (const f of failures) console.error(`FAIL ${f}`);
    if (!failures.length) console.log('PASS');
    return failures.length ? 1 : 0;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

if (process.argv[1] && import.meta.url === new URL(`file://${process.argv[1]}`).href) process.exit(main(process.argv.slice(2)));
