# Subagent and reviewer model routing (user rule, permanent)

Read before delegating to a subagent, delegate, worker or parallel lane, and before
choosing a reviewer model. Every such lane is a Pi agent (`providerInstanceId: "pi"`);
pick the model by the lane's task (ChatGPT Pro is back since 2026-12-03 on the Mac and
the worker; megai#1620, megai#1621):

- `openai-codex/gpt-6.2-sol`, `{ thinking: "high" }`: new features, planning and
  architecture, UI, anything touching auth, money, security, data/schema/migrations or
  production, ambiguous or multi-repo work.
- `opencode-go/deepseek-v4.1-flash`, `{ thinking: "high" }`: search and scouting,
  summaries, bounded bugfixes, refactors and tests outside those areas, mechanical edits,
  git and delivery steps; also any lane whose context passes about 400K tokens.
- `openai-codex/gpt-6.2-sol`, `{ thinking: "xhigh" }`: `/stretch`, security audits, formal
  acceptance.
- Reviewer (`megai-change-review --model`): the other family than the writer (GPT Sol
  medium for DeepSeek work, DeepSeek high for GPT work); it falls back once by itself.
- A provider failing with quota, auth or outage errors: rerun the lane on the next healthy
  model: GPT Sol → `anthropic/claude-opus-5-5` → DeepSeek → `antigravity/gemini-4-hydrogen`.
- Native Claude subagents (the `Agent` tool in a Claude session) name their model the same
  way: `haiku` for search, reading and summaries; `sonnet` for bounded edits, tests and
  mechanical work; the session's own model only for the first bullet's work. Measured
  (megai#1796): 50 of 74 subagents ran on Opus, most of them on search or bounded edits.

Pi sessions do this per prompt through the `megai-model-router` extension (`/route`). Each
router tier has `backups` (config.json) on other providers; a provider that states a quota
reset ("resets in 4h") stays skipped until then. The id is `openai-codex/...`; the old
`openai/...` provider has no subscription.

Lanes: default 5 parallel Pi lanes, each in its own task worktree and its own database.
Delegate only independent work that does not fit one context; a lane gets a narrow brief
and a bounded time budget, and its result is integrated, not re-done.
