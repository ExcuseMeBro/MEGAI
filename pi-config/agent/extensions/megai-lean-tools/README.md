# MEGAI lean tools

Every request carries all declared tool schemas. On 2026-12-19 (claude-opus-5-5, offline
payload, Anthropic count_tokens) tools were 9,771 of 18,010 input tokens; tools used in under
1% of 919 sessions over 14 days (web, image, cache tools) cost ~3.8K tokens per request.

- `defer`: tools whose declarations requests leave out while `codemode` is declared. They stay
  active, so codemode scripts call them (`tools.web_search(...)`); a `<deferred_tools>` section
  names them. Without codemode nothing is hidden.
- `descriptions`: shorter descriptions for declared tools (parameter schemas are unchanged).
- The `<docs>` section is replaced with a two-line version built from the same paths.
- Mechanism: the `prepareLoadout` hook of an internal, hidden, model-only tool `megai_lean_tools`.
- `MEGAI_LEAN_TOOLS=0` disables it at startup. Errors fail open.

Measured (same probe): 18,010 → 13,992 tokens; with the shorter billion-context delegate
prompt (`pi.subagents.prompt` in ~/.config/billion-context/billion-context.json) 13,482.
Test: `node --test lean-tools-core.test.mjs`.
