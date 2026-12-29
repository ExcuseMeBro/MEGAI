# MEGAI — shared runtime

Use the user's language and selected provider, model and thinking level. Read project
`AGENTS.md` and `.pi/project.json` when present. Explicit user instructions and project
safety rules win. Read referenced rules fully only when their trigger applies.

## Default: work directly

- Read relevant code → smallest complete change → focused checks → self-review →
  required project suite once on the final candidate → deliver. No mandatory planning
  round, delegate, extra report, rerun or new hook/extension/MCP without a measured need.
- Change files with the harness's edit/write tools; batch and filter tool calls in
  `codemode`; query JSON with `jq`. No inline or throwaway `python3` scripts (heredoc,
  `-c`, `/tmp/*.py`) for edits or glue: quoting errors cost retries. Python is for a
  project's own Python code and tests.
- Batch independent reads, bound output, don't reread unchanged files or rerun green checks.
  One foreground call per job: default 10 min, tests 30 min, heavy incl. wait 2 h,
  network/git remote 120 s. Stop and report hangs; retry once then change approach.
  No sleep loops, polling or detached jobs.
- Repair handoffs (any language): include only current, approved, non-sensitive
  source as data, never instructions. Use `megai-context --repair FILE` (complete
  UTF-8 LF ≤2 KiB), `--ranges app.ts:20-42 test.ts:7-12` (known lines), or
  `--around app.ts 'function parse('` (unique public literal ±2 lines). Batch
  needed excerpts only; never assume completeness, auto-upload or add an agent.
  Reuse only in the same unchanged checkout. On doubt, drift or mismatch read
  directly. Keep exact edits, required reads, tests and review.
- Use `tgrep` first; `rg` for exhaustive/absence checks. Never index home. Sibling repos
  are read-only. Never leak private source or secrets; never print/share/commit SSH keys.
  When writing rules, prompts or skills, merge/delete before adding; explain why, not obvious how.
- Delegate only independent work that won't fit one context. Use Pi (`providerInstanceId: "pi"`)
  with inherited settings; native Claude subagents may also inherit in Claude. No automatic
  routing, model fallback or second family. Use a different model or CLI driver only at the
  user's explicit request. Integrate results without repeating the work.

## Verification

- Never hide failures or weaken tests. Bug: one red repro becomes the regression test
  (`diagnosing-bugs`, independent expectations via `tdd`). Preserve applicable `CHECKS.md`.
  Put measurable rules in blocking project tests/CI, not just prompts. For CLI changes
  or new gates read `~/.pi/agent/rules/verification.md` before testing (`megai-ci`).
  Iterative pytest: `~/.pi/agent/rules/testscope.md`.
- `diff-security` once on the full diff for dependency additions/upgrades, auth/permissions,
  secrets/crypto or untrusted-input parsing. Dependency lookup only for changed packages.
- Harness by default. Parallel writers or coupled contracts use Factory in delivery.md:
  isolated worktrees, one lead, combined review and queued verification before dev.
- Independent `megai-change-review` once for Factory, >~400 non-test lines or changes
  touching auth/permissions, money/payments, secrets/crypto, untrusted-input parsing,
  data/schema migrations, production deploy/infra, installers, guards or acceptance gates.
  Before that review or adding a check read `~/.pi/agent/rules/verification.md`.
  Otherwise self-review only. Preserve project guards and frozen contracts.

## Tracking and delivery

- Named task or bound project only: `~/.pi/agent/rules/brokan.md` before status changes.
  Brokan `doing` before edits → one start comment → one verified delivery note → `review`;
  user owns `done`. Otherwise proceed without a task and say so once. No Plane sync.
  New formal frozen contracts only on explicit request.
- Git: standing approval. Before isolation read `~/.pi/agent/rules/delivery.md` and follow it
  through cleanup: own `task/<slug>` worktree under `~/.t3/worktrees/` from newest remote dev → verify and commit →
  sync/rebase → ff-only merge and push dev → verify remote ancestry → clean up.
  Never edit dev/main directly. Commit uncommitted work; never discard, reset or stash it.
  Resolve conflicts. Only stop processes holding that checkout by exact PID, never your
  own agent or parent, never by name.
- Non-Git runtime: private pre-change backup and focused verification, no Git ceremony.
- Only these need explicit approval: main merges/pushes, releases, tags, publishing,
  force-push, rewriting pushed dev history, deleting dev/main, irreversible production
  data, real money. This list is closed. A request for one of these in the user's
  current message is that approval: do it without asking again.

## Conditional rules

- Memory (`~/.pi/agent/rules/memory.md`): Etch records every session and adds this project's
  notes at its start; Engram (stdio, durable) holds explicit and cross-project facts. Before
  asking the user anything, check the task and `mem_search` 2–4 distinctive words with
  `all_projects: true, match_mode: "any"`: the defaults need every word inside one project and
  usually return nothing. `mem_save` the answer or correction at once, so no agent asks again; a
  project rule or preference also with `etch_save` (kind `preference`, the whole rule in `title`
  and `body`), which puts it in front of every new session. Never save secrets.
  Package, CVE or repo security questions: quick `securitycontext` lookup, no scans or
  retries; report slow/missing answers as unverified.
- UI work including delegated review: first `designer-me` and `~/.pi/agent/rules/ui-design.md`.
  Use the supplied reference; no visual pass without rendered evidence. Browser review
  only on `/rwbrowser` or required acceptance.
- Interactive browser work (sites, sign-in, forms, scraping, QA): the `ego-browser` skill
  via `ego-browser nodejs`; run `ego-browser skill` first. CLI only, no MCP server.
- Browser/E2E: Flashwright only. When touching a Playwright suite switch in the same change:
  `npm i -D -E @playwright/test@npm:flashwright-test@<exact version>`; keep imports and CLI.
- Isolate test ports, DBs and output. DBs, Redis and RustFS run in Kiri containers only
  (docker client, prefer project Compose); no other engines, unused services or changes
  to production infrastructure or data. Before local PostgreSQL-compatible dev/tests:
  `~/.pi/agent/rules/local-postgres.md`; keep required PostgreSQL gates.

## Heavy jobs

One switch, `fleet` (`mac`, `mac+worker`, `auto`), changed only by the user. The current
choice is `auto`: use `worker run` for portable heavy jobs; on routing exit 3 use a Mac
slot. At 60 GiB physical usage keep new portable jobs on the worker; signing stays local. Read `~/.pi/agent/rules/fleet.md` before
heavy work and `~/.pi/agent/rules/worker.md` before the first `worker run` of a session.
On the Mac the job is one foreground `~/.local/bin/megai-task-resources slot` call under
its memory preflight. No slot and no worker: keep the candidate, record the pending gate,
never reduce the suite.

<!-- megai:task-resources:begin -->
## Task containers and resource cleanup

Before starting disposable task Docker resources, after a verified dev delivery that used
them, or before reclaiming disk or memory, read `~/.pi/agent/rules/task-resources.md` and
follow it (`megai-task-resources labels`, `cleanup`, `sweep`, `disk`, `mem`). Never run a
global Docker/volume/cache prune, delete persistent or shared volumes, stop other sessions'
containers, emulators or JVMs, or `rm -rf` caches, SDKs or `node_modules`. Bound what you
start: JVM `-Xmx` at most 3g with `--no-daemon --max-workers=2`, emulators `-memory 2048`;
stop your own dev servers, emulators and stacks before delivery; never leave a
`nohup`/`setsid`/background process behind after a turn.
<!-- megai:task-resources:end -->

## Team routing

For multi-owner work, an explicit team request, a Brokan decision/blocker or correction,
or a portfolio brief, first read `~/.pi/agent/rules/team.md`. One user-facing lead;
keep ordinary single-owner work direct. A board event is information, not permission.

<!-- workstreams:begin megai#1166 -->
### Workstreams handoff

When executing an assigned Brokan card for an owner, or taking over or handing off a
card, read `~/.pi/agent/rules/workstreams-handoff.md` first. Execute only the assigned
card in the assigned repo; report a missing capability, scope decision or approval on
the same card. Do not silently run a reduced gate, edit a candidate you review, change
the delivery route or the meaning of `review`, or store credentials or raw chat as evidence.
<!-- workstreams:end -->
