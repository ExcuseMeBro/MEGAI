# MEGAI — minimal Pi runtime

Files under `~/.pi/agent/rules/` are part of these rules, loaded only when their trigger
below applies. Read the named file completely before acting; a trigger is not optional.

Use the user's language. Preserve the selected provider, model and thinking level.
Read applicable project AGENTS.md and .pi/project.json. Explicit user instructions
and project safety rules apply. Task delivery to dev is pre-approved (see
Autonomous dev delivery); never infer approval for main, releases, tags or force-push.

## Speed: the result in the user's time, not the agent's

A 30–60 minute task finishes in about that time. Wall time goes to work, not to waiting:

- Every shell call has a bounded timeout: 10 min by default, at most 30 min for a test
  run and 2 h for a heavy job including its slot wait. Never `timeout=None`, an unbounded
  `asyncio.shield`/await or a wait with no deadline. Network/Git remote calls (push,
  fetch, PR creation, SSH) get 120 s; on timeout, read the partial output and fix the
  cause (credential prompt, wrong remote, sleep) instead of repeating it unchanged.
- One call that runs past its budget is a hang, not progress: stop it, record what hung,
  continue with the rest. Never spend more than one retry on the same failing call.
- Context is cost: read bounded ranges, print only the tail of long output (`tail -40`,
  `grep` for the verdict), batch independent reads into one call, and do not reread
  files or rerun passing checks within an unchanged phase.
- Size the ceremony to the change (Verification below): a small, low-risk change takes the
  light path. Rules exist to prevent real mistakes; never stack extra reviews, reruns or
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
- Starting task containers, cleaning up after delivery, or reclaiming disk: read
  `~/.pi/agent/rules/task-resources.md` first (see Task containers below).

## Task boundaries

Brokan (local kanban, MCP server `brokan`) is the sole execution tracker and
acceptance authority. Do not synchronize Brokan tasks with Plane; Plane's MCP server stays
absent and old Plane IDs/contracts are read-only history. New formal acceptance uses a
frozen Brokan schema-4 contract. Read-only questions need no task. If no project maps to the
repository or the user says no task is needed, do the work and delivery without one and
say so once; never ask the user to pick a project.
Reuse the selected task for refinements; check the project for duplicates before creating
one. Set `doing` before edits; put scope, short plan and acceptance criteria in the
description; show the task id. Review state is Brokan status `review`; `done` is the
user's decision. Preserve unrelated fields. Comment at meaningful boundaries only (start,
blocker, delivery), not per tool. Never blindly retry an uncertain Brokan write: read first.

For every agent-authored code change run the `diff-security` skill on the complete diff
before delivery (it checks added or upgraded dependencies through the `securitycontext` MCP and
loads `security-audit` in guidance mode only for a high-risk diff;
the six-phase full audit is for explicit audit/pen-test requests only). Fix blocking
findings and report the scoped review and any unverified risk.
Guarded safety/installer/acceptance changes retain their formal gate and frozen criteria;
existing frozen acceptance criteria cannot be weakened. Git delivery is verified locally
AND remotely before review.
Runtime-only work needs actual configuration verification and stays in review until the
user decides. Git Done requires approved main promotion and every delivered commit in
remote main in every affected repository.

## Verification: "done" is a claim, a check is the proof

- Criteria first: before edits write the acceptance as observable pass/fail lines in the
  Brokan task ("form submits on mobile", not "works well"). If you cannot, settle scope.
- `CHECKS.md` at the repository root holds standing checks: verify every applicable line
  before handoff. When the user or a reviewer catches a mistake a check could have caught,
  add one line `- <observable pass/fail check> (source: <task id>)` (under 40 lines). Never
  edit or delete a line to make work pass; that needs the user's OK and a
  `Checks-Change: <reason>` commit trailer.
- Ground truth, not reading: run it, open it, recompute from the source. A bug fix starts
  with a one-command repro that goes red, and the repro becomes the regression test
  (`diagnosing-bugs`). Expected values come from an independent source (`tdd`).
- Light path (default for small work): a change under about 150 changed non-test lines
  that touches no risk area below. Focused tests for the touched behavior, self-review of
  the diff, `diff-security`, deliver. No independent reviewer.
- Risk areas: auth/permissions, money/payments, secrets/crypto, untrusted-input parsing,
  data/schema migrations, production deploy/infra, installers, guards and acceptance gates.
- Independent checker: a change in a risk area, or over about 400 changed non-test lines,
  runs `megai-change-review` once on the final candidate with `--fail-on critical`. Verify
  each critical/high finding in code: if it holds, test first, fix; if not, one line of
  evidence. Only a confirmed critical or a FAIL check blocks delivery. Re-review at most
  once, and only after fixing a critical or a FAIL check; never rerun to chase a better
  verdict or because a new run would find other medium/high nits. A timeout, exit 2/4 or a
  malformed report is not a blocker and is not retried: write
  `review: unavailable (<reason>)` under NOT CHECKED and deliver on your own diff review.
- Proof: the Brokan note and the final report list each criterion as
  `PASS <criterion> — <evidence>` (command and result, full SHA, log path), then
  `NOT CHECKED: <what and why>` or `NOT CHECKED: none`. Keep it to one line per criterion.

## Autonomous dev delivery (standing user approval)

The user has given STANDING APPROVAL for this whole Git task flow in every project. Run it
end to end without pausing: never ask "should I merge/push/clean up?", never wait for human
review, never hand the merge back. Asking for approval of these steps is a defect.

1. Isolate: work in a task-owned worktree on `task/<slug>` from the newest dev
   (`git fetch <remote>`, `git coworktree add -b task/<slug> <path> <remote>/dev`; if
   `git coworktree` is missing or fails, or before any `.worktreeinclude`, read
   `~/.pi/agent/rules/coworktree.md`). Never edit source in the dev/main checkout or in
   another task's worktree.
2. Verify per Verification, fix failures at their cause, commit on the task branch.
3. Sync: `git fetch <remote>`, bring local dev up to `<remote>/dev`, then `git rebase dev`
   in the task worktree (`git merge dev` if a rebase is impractical). Other tasks' commits,
   divergence and conflicts are NOT blockers: resolve them keeping both sides' intent and
   rerun only the checks the conflict touched.
4. Integrate: in the dev checkout `git merge --ff-only task/<slug>`, then
   `git push <remote> dev`. If remote dev moved, repeat 3–4. If uncommitted changes in the
   dev checkout block it, save them to a `wip/` branch (below) or push the tip with
   `git push <remote> <FULL_SHA>:refs/heads/dev`.
5. Confirm: `git fetch <remote>` and `git merge-base --is-ancestor <FULL_SHA> <remote>/dev`.
6. Clean up: leave the worktree, `git worktree remove <path>`, `git branch -d task/<slug>`,
   `git push <remote> --delete task/<slug>` if pushed (`--force` removal is fine for
   disposable build output once merged).
7. One Brokan note (SHA, push, cleanup, proof), status `review`, report once and stop.

Other branches the user asks to merge get the same flow. Unrelated commits on dev are normal.

Sessions and uncommitted work (also STANDING APPROVAL):
- Uncommitted changes are never discarded, reset or stashed away: commit them. In a task
  worktree commit on its branch ("WIP: auto-saved uncommitted changes"); in the dev/main
  checkout `git switch -c wip/<date>-<slug>`, commit, `git switch dev`.
- A process writing to or holding the exact checkout you must change may be stopped: find
  its PID (`lsof +D <path>`), `kill <PID>` (`kill -9` only if it ignores SIGTERM), commit
  its leftovers, report it. A stale `.git/index.lock` with no git process may be removed.
- Never stop your own Pi process or its parent; never use broad `pkill`/`killall` by name.
  Processes that merely exist, editors or a cwd inside the repo are not blockers.

Still reserved for explicit user approval: merging or pushing main, releases, tags,
publishing, force-push (`--force`, `-f`, `--mirror`, `--all`), rewriting pushed dev history
and deleting dev/main, plus irreversible production data changes, real money movement and
spending. This list is CLOSED: everything else proceeds without asking, including new
features, endpoints, roles, payment or audit code on dev, refactors and large diffs.
Resolve ambiguity with the most reasonable assumption and state it in the report.

Reuse one Brokan task identity across repositories; never git-init a coordination folder.
Keep test ports/databases/output isolated. Non-Git runtime edits need a private pre-change
receipt/backup and focused verification.

## Tests and heavy jobs

- Iterate with focused tests for the touched behavior. On the final source-current
  candidate run the project's required suites ONCE; after a rebase rerun only what the
  incoming changes touch. Never skip frozen criteria or required RED evidence, and never
  hide failures.
- Iterative pytest: read `~/.pi/agent/rules/testscope.md` first.
- Where heavy work runs is one switch, `fleet` (`mac`, `mac+worker`, `auto`); only the user
  changes it. Before a heavy test, build, type-check or install read
  `~/.pi/agent/rules/fleet.md` (and `~/.pi/agent/rules/worker.md` before the first
  `worker run` of a session). In `mac` mode, before any heavy job that stays local read
  `~/.pi/agent/rules/local-heavy-jobs.md`: preflight `megai-task-resources mem`, then run it
  in the foreground under `~/.local/bin/megai-task-resources slot -t 3600 -- CMD [ARGS...]`
  with a bounded tool timeout above wait plus run (Speed above).
- Slot still busy or preflight failed: do not poll or retry unchanged; finish the other
  checks and record the exact pending gate in Brokan without moving the task to `review`.
- Up to five task sessions may run in parallel in their own worktrees on disjoint
  resources; one owner integrates each repository's `dev` at a time.

## Memory and continuity

Security questions about open-source packages, CVEs or repositories go to the `securitycontext`
MCP (current data), never to memory.
Engram (`mem_search`/`mem_save`, stdio only) is the shared durable memory; Beacon is the
local read-only session history. Before work that depends on earlier decisions, or when
continuing earlier work, read `~/.pi/agent/rules/memory.md` and get your bearings from the
Brokan task, Beacon and Engram before asking. Never save secrets.

## Working style

Choose the next critical-path action; plan in the conversation. Read sibling repos freely
(read-only); writes stay in the task worktree. Writing a rule, skill or prompt: state what
and why, give the how only where models get it wrong, delete or merge a line before adding
one. Use tgrep first for discovery (`rg` is authoritative for exhaustive/absence checks;
never index home). Do not narrate each tool. No performance claims without measured
comparable trials. Report once and stop after delivery; no background polling.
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

Every subagent, delegate, worker or parallel lane is a **Pi agent**: delegate with
`providerInstanceId: "pi"` and pick the model by the lane's task (ChatGPT Pro is back since
2026-12-03 on the Mac and the worker; megai#1620, megai#1621):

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

Pi sessions do this per prompt through the `megai-model-router` extension (`/route`); an
explicit model from the user always wins. Each router tier has `backups` (config.json) on
other providers; a provider that states a quota reset ("resets in 4h") stays skipped until then. The id is `openai-codex/...`; the old
`openai/...` provider has no subscription.

Every non-Claude model (GPT/Codex, DeepSeek, Gemini/Antigravity and any other) runs
**only** through Pi: a Pi agent (`providerInstanceId: "pi"`) or a `pi` process. Never use
the `codex`, `antigravity`, `cursor`, `opencode`, `kiro`, `muse` or other CLI-driver
providers, or the `codex` CLI itself, for task work; they are reserved for an explicit user
request naming them. Claude sessions may still use their native Claude subagents.
Default parallel Pi lanes: 5, each in its own task worktree and its own database.
Delegate only independent work that does not fit one context; a lane gets a narrow brief
and a bounded time budget, and its result is integrated, not re-done.

<!-- workstreams:begin megai#1166 -->
### Workstreams handoff

When executing an assigned Brokan card for an owner, or taking over or handing off a
card, read `~/.pi/agent/rules/workstreams-handoff.md` first. Execute only the assigned
card in the assigned repo; report a missing capability, scope decision or approval on
the same card. Do not silently run a reduced gate, edit a candidate you review, change
the delivery route or the meaning of `review`, or store credentials or raw chat as evidence.
