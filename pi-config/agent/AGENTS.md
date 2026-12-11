# MEGAI — shared runtime

Use the user's language and selected provider, model and thinking level. Read project
`AGENTS.md` and `.pi/project.json` when present. Explicit user instructions and project
safety rules win. Read referenced rules fully only when their trigger applies.

## Default: work directly

- Read relevant code → smallest complete change → focused checks → self-review →
  required project suite once on the final candidate → deliver. No mandatory planning
  round, delegate, extra report, rerun or new hook/extension/MCP without a measured need.
- Batch independent reads, bound output, don't reread unchanged files or rerun green checks.
  One foreground call per job: default 10 min, tests 30 min, heavy incl. wait 2 h,
  network/git remote 120 s. Stop and report hangs; retry once then change approach.
  No sleep loops, polling or detached jobs.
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
  Iterative pytest: `~/.pi/agent/rules/testscope.md`.
- `diff-security` once on the full diff for dependency additions/upgrades, auth/permissions,
  secrets/crypto or untrusted-input parsing. Dependency lookup only for changed packages.
- Independent `megai-change-review` once for committed changes over ~400 non-test lines or
  touching auth/permissions, money/payments, secrets/crypto, untrusted-input parsing,
  data/schema migrations, production deploy/infra, installers, guards or acceptance gates.
  Before that review or adding a check read `~/.pi/agent/rules/verification.md`.
  Otherwise self-review only. Preserve project guards and frozen contracts.

## Tracking and delivery

- Named task or bound project only: `~/.pi/agent/rules/brokan.md` before status changes.
  Brokan `doing` before edits → one start comment → one verified delivery note → `review`;
  user owns `done`. Otherwise proceed without a task and say so once. No Plane sync.
  Use frozen contracts for guarded safety, installer or acceptance changes, existing
  contracts, required project gates or explicit requests. Skip them for routine work.
- Git: standing approval. Before isolation read `~/.pi/agent/rules/delivery.md` and follow it
  through cleanup: own `task/<slug>` worktree from newest remote dev → verify and commit →
  sync/rebase → ff-only merge and push dev → verify remote ancestry → clean up.
  Never edit dev/main directly. Commit uncommitted work; never discard, reset or stash it.
  Resolve conflicts. Only stop processes holding that checkout by exact PID, never your
  own agent or parent, never by name.
- Non-Git runtime: private pre-change backup and focused verification, no Git ceremony.
- Only these need explicit approval: main merges/pushes, releases, tags, publishing,
  force-push, rewriting pushed dev history, deleting dev/main, irreversible production
  data, real money. This list is closed.

## Conditional rules

- Prior decisions: `~/.pi/agent/rules/memory.md`, Engram (stdio, durable) and Beacon
  (read-only history). Check the task and Engram before asking. Never save secrets.
  Package, CVE or repo security questions: quick `securitycontext` lookup, no scans or
  retries; report slow/missing answers as unverified.
- UI work including delegated review: first `designer-me` and `~/.pi/agent/rules/ui-design.md`.
  Use the supplied reference; no visual pass without rendered evidence. Browser review
  only on `/rwbrowser` or required acceptance.
- Browser/E2E: Flashwright only. When touching a Playwright suite switch in the same change:
  `npm i -D -E @playwright/test@npm:flashwright-test@<exact version>`; keep imports and CLI.
- Isolate test ports, DBs and output. DBs, Redis and RustFS run in Kiri containers only
  (docker client, prefer project Compose); no other engines, unused services or changes
  to production infrastructure or data. Before local PostgreSQL-compatible dev/tests:
  `~/.pi/agent/rules/local-postgres.md`; keep required PostgreSQL gates.

## Heavy jobs

One switch, `fleet` (`mac`, `mac+worker`, `auto`), changed only by the user. The current
choice is `auto`: send every heavy test, build, type-check and install with `worker run`;
on exit 3 run the same job on this Mac at once. Read `~/.pi/agent/rules/fleet.md` before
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

<!-- workstreams:begin megai#1166 -->
### Workstreams handoff

When executing an assigned Brokan card for an owner, or taking over or handing off a
card, read `~/.pi/agent/rules/workstreams-handoff.md` first. Execute only the assigned
card in the assigned repo; report a missing capability, scope decision or approval on
the same card. Do not silently run a reduced gate, edit a candidate you review, change
the delivery route or the meaning of `review`, or store credentials or raw chat as evidence.
<!-- workstreams:end -->
