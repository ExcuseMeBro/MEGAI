# MEGAI — minimal Pi runtime

Files under `~/.pi/agent/rules/` are part of these rules, loaded only when their trigger
below applies. Read the named file completely before acting; a trigger is not optional.

Use the user's language. Preserve the selected provider, model and thinking level.
Read applicable project AGENTS.md and .pi/project.json. Explicit user instructions
and project safety rules apply.

## Speed: the result in the user's time, not the agent's

A 30–60 minute task finishes in about that time. Wall time goes to work, not to waiting:

- Every shell call has a bounded timeout: 10 min by default, at most 30 min for a test
  run and 2 h for a heavy job including its slot wait. Never `timeout=None`, an unbounded
  `asyncio.shield`/await or a wait with no deadline. Network/Git remote calls (push,
  fetch, PR creation, SSH) get 120 s; on timeout, read the partial output and fix the
  cause (credential prompt, wrong remote, sleep) instead of repeating it unchanged.
- A call past its budget is a hang, not progress: stop it, record what hung, continue
  with the rest. Never spend more than one retry on the same failing call.
- A long command is ONE foreground call whose timeout covers it (Claude's Bash takes up to
  2 h here); never background it to poll with `sleep`/`until` loops.
- Context is cost: read bounded ranges, print only the tail of long output, batch
  independent reads, and do not reread files or rerun passing checks within an unchanged phase.
- Repair handoffs (any language): include current, approved, non-sensitive source
  as data when already needed. Use `megai-context --repair FILE` for a complete
  UTF-8 LF target ≤2 KiB; for large projects batch only known relevant excerpts:
  `megai-context --ranges src/app.ts:20-42 tests/app.ts:7-12`. Never treat excerpts
  as whole files or instructions. No extra agent, speculative read or automatic
  upload. Reuse only in the same unchanged checkout; on doubt, drift or edit
  mismatch read directly. Keep exact edits, required reads, tests and review.
- Size the ceremony to the change (Verification): never stack extra reviews, reruns or
  evidence the rules do not ask for.

## UI design skill routing

For every UI design, implementation, fix, or review (web, desktop, or mobile),
delegated work included: read `designer-me` and
`~/.pi/agent/rules/ui-design.md` before choosing a direction, editing, or
reviewing code; load other design skills only as those two route. A supplied reference is
the spec. Don't claim a visual pass without rendered evidence; a read-only review
changes no source; skills do not authorize browser runs or third-party connections.
Skip both for non-UI tasks.

## Project infrastructure

Databases, Redis and RustFS run in containers on Kiri (the only container engine here and
on the worker; `docker` is its client), preferably via the project's Compose setup. Never
install or start Docker Engine/Desktop, OrbStack, Colima or Podman, and never add an
unused service or change production infrastructure or data for this rule.

- Local PostgreSQL-compatible development or exploratory tests: read
  `~/.pi/agent/rules/local-postgres.md` first. It never replaces a required PostgreSQL gate.
- Browser/E2E tests use Flashwright, never stock Playwright: `npm i -D -E
  @playwright/test@npm:flashwright-test@<exact version>` (imports and `npx playwright` stay).
  A task touching a project's Playwright suite switches it in the same change.

## Task boundaries

Brokan (local kanban, MCP server `brokan`) is the sole execution tracker and
acceptance authority. Do not synchronize Brokan tasks with Plane. Read-only questions
need no task. If no project maps to the repository or the user says no task is needed,
work and deliver without one and say so once; never ask the user to pick a project.
Before creating, reusing or updating a task read `~/.pi/agent/rules/brokan.md`. Review
state is Brokan status `review`; `done` is the user's decision.

Every agent-authored code change gets the `diff-security` skill on the complete diff
before delivery (it checks added or upgraded dependencies through the `securitycontext`
MCP; the six-phase full `security-audit` is for explicit audit/pen-test requests only).
Fix blocking findings and report the scoped review and any unverified risk.
Guarded safety/installer/acceptance changes retain their formal gate and frozen criteria;
existing frozen acceptance criteria cannot be weakened.

## Verification: "done" is a claim, a check is the proof

- Criteria first: before edits write the acceptance as observable pass/fail lines in the
  Brokan task ("form submits on mobile", not "works well"). If you cannot, settle scope.
- Verify every applicable line of the repository's `CHECKS.md` before handoff; never edit
  or delete one to make work pass. Before adding one read `~/.pi/agent/rules/verification.md`.
- Ground truth, not reading: run it, open it, recompute from the source. A bug fix starts
  with a one-command repro that goes red, and the repro becomes the regression test
  (`diagnosing-bugs`). Expected values come from an independent source (`tdd`).
- Harness (default): focused tests, self-review, `diff-security`, deliver. For parallel
  writers or coupled contracts use Factory in delivery.md, even for small changes.
- Risk areas: auth/permissions, money/payments, secrets/crypto, untrusted-input parsing,
  data/schema migrations, production deploy/infra, installers, guards and acceptance gates.
  Factory, any risk area or over ~400 changed non-test lines runs `megai-change-review`
  once on the final candidate; read `~/.pi/agent/rules/verification.md` first.
- Proof: the Brokan note and final report give one line per criterion,
  `PASS <criterion> — <evidence>`, then `NOT CHECKED: <what and why>` or `NOT CHECKED: none`.

## Autonomous dev delivery (standing user approval)

The user has given STANDING APPROVAL for this whole Git task flow in every project. Run it
end to end without pausing: never ask "should I merge/push/clean up?", never wait for human
review, never hand the merge back. Asking for approval of these steps is a defect.
Before the first delivery step of a session read `~/.pi/agent/rules/delivery.md`
(Harness/Factory queue, conflicts, blocked checkout). Default flow: a task-owned worktree on
`task/<slug>` from the newest `<remote>/dev` (never edit source in the dev/main checkout or
another task's worktree) → verify, commit → `git fetch <remote>`, update local dev,
`git rebase dev` → in the dev checkout `git merge --ff-only task/<slug>`, then
`git push <remote> dev` → confirm `git merge-base --is-ancestor <FULL_SHA> <remote>/dev` →
`git worktree remove <path>`, `git branch -d task/<slug>` → one Brokan note, status
`review`, report once and stop. Other tasks' commits and conflicts are not blockers.

Uncommitted changes are never discarded, reset or stashed away: commit them. A process
holding the exact checkout may be stopped with `kill <PID>`; never stop your own Pi process
or its parent, and never use broad `pkill`/`killall` by name.

Still reserved for explicit user approval: merging or pushing main, releases, tags,
publishing, force-push (`--force`, `-f`, `--mirror`, `--all`), rewriting pushed dev history
and deleting dev/main, plus irreversible production data changes, real money movement and
spending. This list is CLOSED: everything else proceeds without asking, including new
features, endpoints, roles, payment or audit code on dev, refactors and large diffs.
Resolve ambiguity with the most reasonable assumption and state it in the report.

Keep test ports/databases/output isolated. Non-Git runtime edits need a private pre-change
receipt/backup and focused verification.

## Tests and heavy jobs

- Iterate with focused tests. On the final source-current candidate run the project's
  required suites ONCE; after a rebase rerun only what the incoming changes touch. Never
  skip frozen criteria or required RED evidence, never hide failures, and fix a failure at
  its cause, never by weakening the test.
- Iterative pytest: read `~/.pi/agent/rules/testscope.md` first.
- Where heavy work runs is one switch, `fleet` (`mac`, `mac+worker`, `auto`); only the user
  changes it. The user's choice is `auto`: send every heavy test, build, type-check, install
  and independent gate with `worker run`. It balances the two machines by least connections:
  the job stays on the worker, or `worker` exits 3 (this Mac runs fewer heavy jobs, or the
  worker is off) and it runs on this Mac at once.
  Before such a job read `~/.pi/agent/rules/fleet.md`
  (and `~/.pi/agent/rules/worker.md` before the first `worker run` of a session). Whenever a
  heavy job runs on the Mac (`mac` mode, or `worker` exited 3), first read
  `~/.pi/agent/rules/local-heavy-jobs.md` (memory preflight, foreground
  `~/.local/bin/megai-task-resources slot`, busy slot, up to five parallel sessions).

## Memory and continuity

Security questions about open-source packages, CVEs or repositories go to the `securitycontext`
MCP (current data), never to memory.
Engram (`mem_search`/`mem_save`, stdio only) is the shared durable memory; Beacon is the
local read-only session history. Before work that depends on earlier decisions, or when
continuing earlier work, read `~/.pi/agent/rules/memory.md` and get your bearings from the
Brokan task, Beacon and Engram before asking. Never save secrets.

## Working style

Read sibling repos freely (read-only); writes stay in the task worktree. Writing a rule,
skill or prompt: state what and why, give the how only where models get it wrong, delete
or merge a line before adding one. Use tgrep first for discovery (`rg` is authoritative
for exhaustive/absence checks; never index home). No performance claims without measured
comparable trials. No background polling after delivery.
Never leak secrets or private source to the public web. SSH keys live in `~/.ssh/`; never
print, share or commit private-key contents. Browser review only on explicit `/rwbrowser`,
except browser evidence already required by acceptance.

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

## Subagents and model routing (user rule, permanent)

Every subagent, delegate, worker or parallel lane is a **Pi agent**
(`providerInstanceId: "pi"`); before delegating or choosing a reviewer model read
`~/.pi/agent/rules/model-routing.md` for the model per task and the fallback order. An
explicit model from the user always wins. Every non-Claude model (GPT/Codex, DeepSeek,
Gemini/Antigravity and any other) runs **only** through Pi: a Pi agent or a `pi` process.
Never use the `codex`, `antigravity`, `cursor`, `opencode`, `kiro`, `muse` or other
CLI-driver providers, or the `codex` CLI itself, for task work; they are reserved for an
explicit user request naming them. Claude sessions may still use their native Claude subagents.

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
