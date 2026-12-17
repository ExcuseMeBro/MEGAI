# MEGAI lean prompt

Pi lists every skill (name, full description, path) in the system prompt on every
model request. With 176 skills that is 90k chars, about 70% of the prompt, while
sessions load a handful. On `before_agent_start` this extension keeps the full entry
only for the skills in `config.json` `full` and lists the rest in `<skill_catalog>`:
one `name: trigger` line under a shared path, or the name alone for `nameOnly` skills.

Measured with `prompt-probe.mjs` (2026-12-04, 176 model-visible skills): system prompt
131,051 → 65,643 chars; every skill name is still in the prompt. Earlier (gpt-6.1-sol,
~90 skills): input tokens per request 23,767 → 13,501, and the model found and read
compacted skills (`eas-update`, `ask-sonner`) from the catalog.

- Only the per-run copy of the prompt options changes: skill files, the registry and
  `/skill:name` commands are untouched. Without a `read`/`bash` tool it does nothing.
- `full`: skills that keep their full description (frequent or always-relevant ones).
  `limit`: trigger length. `minSkills`: below this many compactable skills, no-op.
- `nameOnly`: skills listed by name alone, because the name says when to use them
  (`perl-testing`, `laravel-security`). An exact name, or a prefix ending in `*`. Meant
  for stacks no project here uses; the skill stays enabled and loadable by path.
- `MEGAI_LEAN_PROMPT=0` disables it. Errors fail open (default listing stays).

## When another extension returns `systemPrompt`

Returning `systemPrompt` from `before_agent_start` freezes the prompt: Pi stops
rendering the prompt options, so sections and skill changes made by later extensions
are dropped without an error. From megai#1471 to megai#1668 the `ipython` extension did
this and the catalog never appeared. Now `ipython` and `megai-factory` add a section
instead. When some other extension still returns a prompt first (`pi-autoresearch` in
its mode), this extension compacts the rendered `<available_skills>` text, only when
every compacted skill is found in the shape Pi renders; otherwise the prompt is left
alone. It cannot bring back sections that extensions loading after the freeze add
(such as MCP discovery): the probe reports that case.

In a new extension, add prompt text with `event.systemPromptOptions.sections`.

## Checks

- `node --test lean-core.test.mjs`: the catalog, the rendered-prompt rewrite and the
  probe's checks.
- `node prompt-probe.mjs [--max-chars 80000] [--max-full 12] [--require <section>]... [-- <pi args>]`:
  runs `pi -p` with a throwaway extension that captures the provider payload and exits
  before the request (nothing is sent), and prints the size of each prompt section. It
  fails when the catalog is missing, more than `--max-full` skills are listed in full,
  the prompt is over `--max-chars`, a model-visible skill is no longer named anywhere in
  the prompt, a `--require` section is absent, or `ipython` is active without its
  `<unharnessed>` section.
- `--require mcp_servers` checks MCP visibility: either a legacy `<mcp_servers>`
  list or an active `codemode` tool with an `mcp__…` namespace listed in
  `<codemode>` (Pi 1.10). Connecting counts as advertised, not a health check.
  Run `node probe-installed.mjs` on a configured host: normal must pass, then
  `-- --no-mcp` must capture a prompt and exit 1 for missing MCP alone.
