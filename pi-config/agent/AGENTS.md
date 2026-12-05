# MEGAI — minimal Pi runtime

Files under `~/.pi/agent/rules/` are part of these rules, loaded only when their trigger
below applies. Read the named file completely before acting; a trigger is not optional.

Use the user's language. Preserve the selected provider, model and thinking level.
Read applicable project AGENTS.md and .pi/project.json. Explicit user instructions
and project safety rules apply. Task delivery to dev is pre-approved (see
Autonomous dev delivery); never infer approval for main, releases, tags or force-push.

## UI design skill routing

For every UI design, implementation, fix, or review (web, desktop, or mobile),
delegated work included: read `designer-me` and
`~/.pi/agent/rules/ui-design.md` before choosing a direction, editing, or
reviewing code; load other design skills only as those two route. A supplied reference is
the spec. Don't claim a visual pass without rendered evidence; a read-only review
changes no source; skills do not authorize browser runs or third-party connections.
Skip both for non-UI tasks.

## Project infrastructure

In every project, run databases, Redis, and RustFS in containers on Kiri when those services are used. Kiri is the only container engine on this Mac and on the worker PC: the `docker` command there is a client of Kiri. Never install or start Docker Engine, Docker Desktop, OrbStack, Colima or Podman. Configure local development and tests accordingly, preferably with the project's existing Docker Compose setup. Do not add an unused service or change production infrastructure or existing data solely to satisfy this rule.

- Before local PostgreSQL-compatible development or exploratory tests read
  `~/.pi/agent/rules/local-postgres.md` (pgrust first, isolated, synthetic data). It never
  replaces a required PostgreSQL gate and is never used for production or existing data.
- Browser/E2E tests use Flashwright, never stock Playwright: `npm i -D -E
  @playwright/test@npm:flashwright-test@<exact version>` (imports and `npx playwright` stay).
  A task touching a project's Playwright suite switches it in the same change.

## Task boundaries

Brokan (local kanban, MCP server `brokan`) is the sole execution tracker and
acceptance authority. Do not synchronize Brokan tasks with Plane or invoke the retired
sync entrypoint. Plane's MCP server stays absent. New formal acceptance uses a frozen Brokan
schema-4 contract with local task/hash readback. Previously approved Plane
contracts and evidence remain historical; never weaken frozen criteria. Read-only questions need no task. Before changes resolve an existing project from config or
verified repository identity. Brokan tracking is bookkeeping, never a reason to stop
coding: if no project maps to the repository or the user says no task is needed, do
the work and delivery without a Brokan task, say so once in the report, and do not
ask the user to pick a project.
Reuse the selected task for refinements. Before creating a task, inspect the
relevant Brokan project and human tasks to avoid duplicates. Start `todo`, then
`doing` before edits. Record scope, short plan and acceptance criteria in the
task description; show the task identifier. Review state is Brokan status `review`,
never a review tag; completion is status `done` only on the user's decision.
Preserve unrelated task fields. Post concise evidence-backed notes at meaningful
boundaries, not per tool. Report blockers promptly. Never blindly retry uncertain
Brokan writes: read the task first. Preserve imported Plane task IDs and historical
source UUID markers as read-only provenance; never invent or reuse a Plane
`PROJECT-N` identifier for a new Brokan task. No automatic or implicit task-data
synchronization is permitted. The legacy PROJECTTASKS/TEMADA archive is not a task
tracker; do not write new tasks there.

Run focused acceptance checks and self-review the complete diff before handoff.
For every agent-authored code change, run the `diff-security` skill on the complete
changed-code diff before delivery (trust boundaries, attacker-controlled inputs,
authorization, secrets, dependencies, unsafe execution). For a high-risk diff, as
`diff-security` defines it, it also loads `security-audit` in guidance mode. Trace suspected failures to source and concrete impact;
fix blocking findings, rerun affected checks, and report the scoped security review
and any unverified risk in the task. This is not exhaustive coverage or an enforced
CI/Git gate. Do not run the skill's six-phase full audit or create its artifacts for
routine coding; use full audit only for an explicit codebase audit/pen-test or
requested report. Its sandbox and non-production constraints govern audit-specific
dynamic validation.
Guarded safety/installer/acceptance changes retain their formal gate and frozen criteria;
existing frozen acceptance criteria cannot be weakened. Manual work uses the one
independent checker in Verification below, no further duplicate reviewer; Factory gates each Git candidate through an
independent read-only reviewer before dev (end with `FACTORY_READY <sha>`, then
push dev as its own bash call). Revalidate task and source before boundary writes.
Git delivery must be verified locally AND remotely before review, never
local-only. Runtime-only work needs actual configuration verification, not invented
Git delivery, and remains in review until the user's completion decision.
Git Done requires explicitly approved main promotion and verified inclusion of
EVERY delivered commit in remote main in EVERY affected repository.

## Verification: "done" is a claim, a check is the proof

- Criteria first: before edits, write the task's acceptance as pass/fail lines in
  the Brokan task (observable: "form submits on mobile", not "works well"). If you
  cannot write them, settle scope first. A large task (schema/data migration,
  multi-repo, multi-day) checks its plan against the criteria before building.
- `CHECKS.md` at the repository root holds the project's standing checks: read it
  before work and verify every applicable line before handoff. When the user, a
  reviewer or a Factory lesson catches a mistake a check could have caught, add one
  line in the same change (create the file if missing):
  `- <observable pass/fail check> (source: <task id>)`, under 40 lines. Never edit or
  delete a line to make work pass; removing, rewriting or merging lines needs the
  user's OK and a `Checks-Change: <reason>` commit trailer, or the review gate blocks.
- Ground truth, not reading: run it, open it, click it, recompute numbers from the
  source. Asking yourself "are you sure?" or re-reading your own code is not a check.
  For a bug fix the RED test reproduces the reported symptom before the fix: a
  one-command repro goes red before any theory, then 3-5 ranked hypotheses tested one
  change at a time, and the repro becomes the regression test (`diagnosing-bugs`).
  Expected values come from an independent source (literal, worked example, spec),
  never recomputed the way the code does (`tdd`).
- Independent checker: every code change except docs-only or single-line mechanical
  ones runs `megai-change-review` (fresh read-only Pi process; it sees the goal, the
  diff and `CHECKS.md`, never your reasoning, and cannot edit). Its default is no: a
  critical/high finding or a FAIL check blocks delivery. Fix and re-review at most 3
  rounds, then record the exact blocker in Brokan and report.
- Proof on every pass: the Brokan review note and the final report list each
  criterion and applicable check as `PASS <criterion> — <evidence>` (command and
  result or worker job, full SHA, screenshot/log path, link), then
  `NOT CHECKED: <what was not verified, and why>` or `NOT CHECKED: none`, so a
  mocked, skipped or untested path is never hidden behind green passes. A pass
  without proof is a claim; "done" with no proof is level 0.

## Autonomous dev delivery (standing user approval)

The user has given STANDING APPROVAL for this whole Git task flow in every project.
Run it end to end without pausing: never ask "should I merge/push/clean up?", never
wait for human review or approval, never stop at "ready to merge" or hand the merge
back to the user. Asking for approval of these steps is a defect, not caution.

1. Isolate: implement in a task-owned worktree on `task/<slug>` created from the
   newest dev (`git fetch <remote>`, then `git coworktree add -b task/<slug> <path> <remote>/dev`).
   Use `git coworktree add` wherever you would run `git worktree add`; if it is missing
   or fails, read `~/.pi/agent/rules/coworktree.md` (also before any `.worktreeinclude`).
   Never edit source directly in the dev/main checkout or in another task's worktree.
2. Verify: run the project's relevant tests/lint/build and self-review the diff. Fix
   failures and rerun until green, then commit the task changes on the task branch.
3. Sync: `git fetch <remote>`; bring local dev up to `<remote>/dev` (fast-forward, or a
   normal merge if local dev has unpushed commits), then `git rebase dev` in the task
   worktree (`git merge dev` if a rebase is impractical). Commits from other branches
   or tasks on dev, divergence and conflicts are NOT blockers: resolve conflicts
   yourself keeping both sides' intent, fix breakage, rerun the tests and continue.
4. Integrate: in the dev checkout `git merge --ff-only task/<slug>`, then a normal push
   `git push <remote> dev`. If the push is rejected because remote dev moved, repeat
   steps 3-4. If uncommitted changes in the dev checkout block the fast-forward,
   save them to a `wip/` branch (see Sessions below) and continue; if that is
   impossible, push the tip with `git push <remote> <FULL_SHA>:refs/heads/dev`.
5. Confirm with one check: `git fetch <remote>` and
   `git merge-base --is-ancestor <FULL_SHA> <remote>/dev`. No human check follows.
6. Clean up immediately after the merge: leave the worktree directory,
   `git worktree remove <path>`, `git branch -d task/<slug>`, and
   `git push <remote> --delete task/<slug>` if it was pushed. Your own merged task
   worktree is released even though your session used it. If removal refuses, commit
   task files that belong in the change; disposable untracked build output may be
   removed with `git worktree remove --force <path>` because the branch is merged.
7. Add a short note (SHA, push result, cleanup) to the Brokan task, set status
   `review`, report once and stop.

Other branches: when the user asks to merge/deliver other branches or finished task
branches, apply the same flow to each one: sync with dev, fix conflicts and failing
tests, merge, push, clean up. Unrelated commits already on dev are normal.

Sessions and uncommitted work (also STANDING APPROVAL, do it without asking):
- Uncommitted changes are never discarded, reset or stashed away: commit them. In a
  task worktree commit on its branch (`git add -A`, `git commit -m "WIP: auto-saved
  uncommitted changes"`). In the dev/main checkout first `git switch -c
  wip/<date>-<slug>`, commit, then `git switch dev`, so dev gets only tested work.
  An unmerged WIP branch is kept; its worktree may be removed (commits are safe).
- A Pi session, dev server, Flutter run or other process writing to or holding
  the exact checkout you must change may be stopped automatically: find its PID
  (`lsof +D <path>`, `ps -o pid,ppid,command`), `kill <PID>` (`kill -9 <PID>` only if
  it ignores SIGTERM), commit its leftover changes as above, continue, and report
  what you stopped. A stale `.git/index.lock` with no running git process may be
  removed.
- Never stop your own Pi process or its parent; never use broad `pkill`/`killall`
  by name (that kills every session, including yours). Processes that merely exist,
  an open editor/IDE or a cwd inside the repo are not blockers; leave them running.

Still reserved for explicit user approval: merging or pushing main, releases, tags,
publishing, force-push (`--force`, `-f`, `--mirror`, `--all`), rewriting pushed dev
history and deleting dev/main. Explicit persistent-branch requests override dev routing.
This list (plus irreversible production data changes, real money movement and
spending) is CLOSED: everything else is routine and proceeds without asking, including
new features, endpoints, fields, roles/permissions, payment or audit code on dev,
refactors and large diffs. Resolve ambiguity with the most reasonable assumption from
the code and the request, implement it, and state it in the report.

Reuse one Brokan task identity across repositories; never git-init a coordination
folder. Keep test ports/databases/output isolated. Use native Git, not retired
workflow launchers. Non-Git runtime edits need a private pre-change receipt/backup
and focused verification.


## TestScope for pytest

Before iterative pytest runs read `~/.pi/agent/rules/testscope.md`. Required suites,
final acceptance gates and intentional full runs use `TESTSCOPE=off`; a selected run
is never full-suite evidence. Never auto-install it or edit unrelated projects.

## Fleet mode and the shared worker PC

- One switch decides where heavy work runs: `fleet` shows it, `fleet mac`
  (default) keeps everything on this Mac, `fleet mac+worker` adds the shared worker
  PC (`bro@100.118.29.6`, 20 CPU / 31 GB / Kiri, key-based SSH over Tailscale), and
  `fleet auto` uses the worker while it answers and this Mac when it does not.
  Only the user switches it; agents read it (`fleet`) before heavy work and never change it.
  On bro itself the switch does not apply: agents there skip `fleet` and the Mac
  preflight and run heavy work locally under `~/.pi/agent/rules/worker.md`.
- `mac` mode: heavy tests, builds, type-checks and installs run on the Mac under
  `~/.pi/agent/rules/local-heavy-jobs.md` (preflight, lock, memory bounds); `worker
  run`/`exec`/`agent start` exit 3. Acceptance evidence is the local run on the
  candidate's full SHA. Do not ask the user to turn the worker on.
- `mac+worker` mode: heavy jobs go through `~/.local/bin/worker` in every project and
  agent (Pi, Claude Code, Codex); the Mac keeps editing, git, light checks and what
  needs the Mac itself (iOS simulator/Xcode, Android emulator, a local browser or
  device, macOS-only tooling), and takes the job when `worker status` fails (report it).
  Before the first `worker run` of a session read `~/.pi/agent/rules/worker.md`. Only
  dummy/test values go in `--env-file`; GPU only when the task needs it. Acceptance:
  run the required suite with `--ref <full SHA>` on the project's engine/version (a
  database the suite needs runs in the job, never shared or production data) and
  record "worker" and the job name.
- `auto` mode: treat it as `mac+worker`, but `worker run`/`exec`/`agent start` first probe
  the worker (cached 30 s) and exit 3 when it does not answer. On exit 3 run the same job
  on the Mac at once under the `mac` rules, without asking or retrying the worker, and
  record "Mac (worker unreachable)" with the evidence.
- The Mac is the primary host: agent threads, task worktrees and the Brokan
  board live here. The board runs as the LaunchAgent
  `com.github.excusemebro.brokan` at http://localhost:1317 with data in
  `~/brokan`, and agents use stdio `brokan mcp` against it (no remote
  `brokan connect`, no SSH tunnel to bro).
- Never send production secrets, `.env` files with real values or private keys
  to the worker; it receives source and test configuration only.

## Parallel delivery on this Mac

- Up to five independent task sessions may run in their own worktrees on disjoint
  resources. Assign a single owner for each repository's delivery; never integrate
  two changes into the same `dev` concurrently.
- Before starting any heavy job that must stay local, read
  `~/.pi/agent/rules/local-heavy-jobs.md`. Its `megai-task-resources mem` thresholds
  replace the defaults under Memory and process bounds; unavailable memory data means
  defer. The job runs in the foreground under
  `~/.local/bin/megai-task-resources slot -t 3600 -- CMD [ARGS...]` (waits up to an hour for
  a busy slot inside the turn; the tool timeout must exceed wait plus run, e.g. Pi ipython
  `bash(..., timeout=None)` or a Codex `timeout_ms`; a short default ends it early); keep the lock files. Never end the turn with the job "queued": hosts such as T3 Code show
  only work inside the current run.
- Slot still busy after that wait, or failed preflight: do not poll or retry unchanged.
  Record the exact pending gate in Brokan without moving it to `review`. No reduced
  suite, early push or review status substitutes for required evidence.

## Persistent memory (Engram)

Engram (MCP server `engram`, database `~/.engram/engram.db`) is the default shared
memory for Pi, Claude Code and Codex; agentmemory is retired, never start it again.
Use `mem_search` before work that depends on earlier decisions (add `all_projects=true`
when the current project has no match) and `mem_save` for verified durable facts. Never
save secrets. Run it only as stdio `engram mcp`: no `engram serve`, `cloud` or `setup`.

Beacon (MCP server `beacon`, log `~/.beacon/endpoint/logs/runtime.jsonl`) runs beside
Engram as the local, read-only session history of Pi, Claude Code and Codex. Use its
`search_activity`/`summarize_activity` for what an earlier session actually did
(commands, files, errors, tokens); verified conclusions still go to Engram, which stays
the only durable memory. Beacon stays local: never `beacon endpoint connect`,
`beacon mcp connect`, `beacon share`, `beacon login` or `memory evaluations run`, and
keep `BEACON_TELEMETRY=0`, `BEACON_INTEL=0`.

Claude Code and Codex also keep their own memories, which the other agents cannot
see: when you save a durable fact there, `mem_save` it to Engram too. Continuing
earlier work in a fresh session: get your bearings yourself from the Brokan task and
its comments, Beacon `summarize_activity` for the repo, and Engram, before asking.

## Bounded context and continuity

Choose the next critical-path action; avoid speculative tooling or duplicate rules.
When a task spans a system of repos, read the sibling repos freely (read-only); writes
stay in the task's worktree. Plan in the conversation; plan mode is not used for routine work.
Writing or editing a rule, skill or prompt: state what and why, and give the how only
where models get it wrong; delete or merge a line before adding one.
For Brokan discovery, keep project task listings concise and read full descriptions
for selected candidates; inspect all relevant pages when checking duplicates. Discover
related deferred tools together once, then reuse them within the unchanged phase.
Reuse verified IDs, paths and results within the same unchanged phase; reread on
actual drift, uncertainty or boundary validation, not after every tool. Batch
independent read-only checks in one parallel tool call when available, or one
bounded shell batch; do not spend a model round trip between independent checks.
Only parallelize disjoint resources; dependent operations and stateful writes stay
ordered. Do not narrate each tool. Comment once per meaningful boundary.
Before long SSH/Docker/probe/benchmark runs, use a bounded connectivity/readiness
smoke check; inspect partial output before retry. Never repeat a timeout unchanged
or use shell sleep/status-poll loops. Keep required acceptance checks and shared
resource coordination. Inspect bounded source/log ranges; never dump whole session JSONL
or bundles. Read-only metrics must emit metadata, not prompts/tool arguments/secrets.
No model/transport performance claims without measured comparable trials. Report once
and stop after acceptance/delivery; no background polling or redundant checks.

During implementation run focused tests for touched behavior. On the final
source-current candidate, run ALL required suites/gates before handoff/delivery.
Reuse still-valid evidence within an unchanged phase; rerun affected checks after
source, dependency, environment or target drift, or when a gate requires a fresh run.
Batch tests only with disjoint resources. Never skip frozen criteria, required RED
evidence or formal acceptance, lower timeouts or hide failures to save time.

Never leak secrets/private source to public web.
SSH keys live in `~/.ssh/`. For authorized SSH work, use existing keys there;
never print, share, or commit private-key contents.

Use tgrep first for literal/regex discovery and filename globs, then read source.
Live scans need no index. Native rg is authoritative for exhaustive/fresh references,
absence, excluded files and acceptance/security. Empty/truncated/indexed results do
not prove completeness. For repeated queries only, build a task-owned external index;
verify root/options/ownership/readiness before index_path. Never index home or start
indexing at Pi launch; stop only owned servers. FSearch stays uninstalled. Do not
re-enable Headroom, legacy discovery, global skill/prompt bundles, role routing or
background automation for workflow compliance. Browser review is only on explicit
/rwbrowser, except browser evidence already required by acceptance.

<!-- megai:task-resources:begin -->
## Task containers and resource cleanup

Before starting disposable task Docker resources, run `~/.local/bin/megai-task-resources labels --repo <task-worktree> --task <unique-task-session-slug>` and apply all returned `io.megai.repo`, `io.megai.task`, `io.megai.disposable=true` labels explicitly to task containers, built images, networks and disposable named volumes; Compose service labels do not propagate to these. Use isolated Compose project names. Never label shared/dev/production data disposable; persistent volumes stay external/unlabelled. Prefer `--rm`, tmpfs for ephemeral data, and bounded container CPU/memory/logs.

After verified remote dev delivery and before removing the clean `task/*` worktree, quiesce only that task's runners, run `~/.local/bin/megai-task-resources cleanup --repo <task-worktree> --task <same-slug> --context kiri --commit <full-delivered-HEAD-SHA>` to preview, inspect the exact resources, then repeat with `--apply` (the helper checks remote-dev ancestry itself). Run synchronously as part of delivery for Pi, Codex and Claude, not via hooks/timers/background automation. A missing tool, refusal or failed cleanup is a reported blocker, never permission to substitute global prune. Record results, then remove the merged worktree/branch normally. Existing unlabelled resources are never adopted or deleted.

Leftovers from finished or interrupted sessions are reclaimed only with the same tool, never ad hoc: `sweep --context kiri --anonymous-volumes` (preview first), `sweep --temp-clusters` (orphaned temp PostgreSQL servers), `sweep --idle-servers`, and `caches` (unreferenced Gradle version caches only). Disk pressure is measured, never guessed: `disk --kiri` is read-only; `disk --apply --xcode --builders --temp-clusters` removes only named rebuildable artifacts; `disk --apply --kiri` requires the Kiri VM stopped and follows the sequence in MEGAI `docs/task-resources.md`. Never reclaim space with `rm -rf` on caches, SDKs, device support, sources, `node_modules` or another session's build/temp directories, and never delete named/persistent data volumes.

## Memory and process bounds

Host RAM is shared, not per-task. These bounds cover processes on this Mac; `worker run` jobs follow the worker limits in Shared worker PC. Before any build, emulator, container stack or browser run, check `~/.local/bin/megai-task-resources mem` and skip or defer heavy work while swap is above half of its total or the compressor exceeds a fifth of RAM. Bound every process you start: JVM `-Xmx` at most 3g with `--no-daemon --max-workers=2`, emulators with `-memory 2048` and AVD `hw.ramSize` at or below 2048, at most N heavy jobs via `megai-task-resources slot` (default 3; shared `MEGAI_HEAVY_SLOTS` clamped to 1–6). Stop your own dev server, emulator, file watcher and container stack before delivery and before an unrelated heavy job; another session's are not yours to stop. Start long-lived processes only through the task runner that will stop them; never leave a `nohup`/`setsid`/background process behind after a turn, and never hoist a process into the background just to avoid a timeout. `sweep --idle-servers --apply` stops only dev servers older than `--min-idle-hours` (default 8) with zero established clients; emulators, IDEs, Docker VMs and other sessions' JVM daemons are reported by `mem`, never auto-stopped.

Never run global Docker/volume/cache prune after a task, remove persistent/shared volumes, stop unrelated containers/JVMs, or truncate/reset Kiri's disk. Shared BuildKit uses GC (this Mac: 8 GiB target, 300s idle), not per-task prune; keep the Kiri 64 GiB disk ceiling. For isolated Gradle checks use `--no-daemon --max-workers=2` and bounded JVM memory; don't rewrite global settings or kill other sessions' daemons. Details: MEGAI `docs/task-resources.md`. Preserve provider/model/thinking settings.
<!-- megai:task-resources:end -->

## Subagents and model routing (user rule, permanent)

Every subagent, delegate, worker or parallel lane is a **Pi agent**: delegate with
`providerInstanceId: "pi"`. Real implementation work uses `openai-codex/gpt-6.2-sol` with
`{ thinking: "high" }` (ChatGPT Pro subscription, restored 2026-12-03, logged in on the
Mac and the worker; megai#1620). Light lanes (search, summaries, mechanical edits) and any
lane where `openai-codex` fails use `opencode-go/deepseek-v4.1-flash`. The model id is
`openai-codex/...`; the old `openai/...` provider has no subscription.

GPT models are used **only** through Pi agents. Never delegate to the `codex`,
`claudeAgent`, `cursor` or other CLI-driver providers for GPT work; those drivers are
built on non-Pi runtimes and are reserved for an explicit user request naming them.
Default parallel Pi lanes: 5, each in its own task worktree and its own database.

<!-- workstreams:begin megai#1166 -->
### Workstreams handoff

When executing an assigned Brokan card for an owner, or taking over or handing off a
card, read `~/.pi/agent/rules/workstreams-handoff.md` first. Execute only the assigned
card in the assigned repo; report a missing capability, scope decision or approval on
the same card. Do not silently run a reduced gate, edit a candidate you review, change
the delivery route or the meaning of `review`, or store credentials or raw chat as evidence.
