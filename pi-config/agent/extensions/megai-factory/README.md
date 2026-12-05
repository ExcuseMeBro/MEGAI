# Factory: opt-in Brokan long runs in Pi

Factory runs one verified repository’s `doing`, then `todo` tasks in board order, one at a time by default. It takes an initial snapshot, rereads each task before starting or continuing it, and rereads the board when the batch runs dry, so tasks added meanwhile run in the same batch. The selected Pi model and thinking level do not change. Factory itself only reads Brokan, except that it adds the tasks of due [routines](#routines); the agent uses the existing Brokan tools and repository workflow for edits, acceptance, delivery and `review`, and an [independent reviewer](#independent-review-gate) approves each Git candidate before delivery. Factory does not set `done`, start without a request, or run a process outside Pi. Watch mode keeps checking Brokan only inside the Pi session where you start it.

## Setup (Pi 1.5.2)

Copy this directory to `~/.pi/agent/extensions/megai-factory/` (do not overwrite an existing local copy without backing it up), then use `/reload` or restart Pi. This is not installed by default. The local Brokan web API on `127.0.0.1:1317` and existing Brokan tools must be available. Start from the trusted Git checkout, not a scratch chat. By default the GitHub `origin` repository name must match the Brokan slug, and the full owner/repo must be linked in Brokan. If the link is missing or the slug differs, add `"brokanProject": "your-slug"` to the root `.pi/project.json`. A project named in the invocation must still match the binding.

## Run and stop

- `/factory`: take a batch from the current repository’s project.
- `/factory your-slug#123`: run just that task if eligible. `/factory your-slug` uses the same project-wide batch as `/factory`.
- Plain prompt: `factory run`, `factory run your-slug#123`, or `Brokandagi todo va doing tasklarni oxirigacha bajar`. Other prompts do not start Factory.
- `/factory parallel`: prepare up to five tasks at once. Use `/factory parallel 2` through `/factory parallel 5` to set the width, or the equivalent plain prompt `factory run parallel [2–5]`.
- `/factory watch`: keep Factory armed in this open Pi session (see below). `/factory watch parallel [2–5]` and `/factory watch your-slug` work too, and so do the plain prompts `factory watch`, `brokanni kuzatib bajar` and `brokandagi yangi tasklarni avtomatik bajar`.
- `/factory status` shows the current task and queue; `/factory stop` stops. Esc also interrupts an active Pi turn; use `/factory stop` while the first parallel wave is preparing. User input mid-run takes over from Factory, and UI prompts halt automatic continuation.

Factory skips human tasks, archived projects, and all other columns. It hands off on a readback of `review` or `done`, pauses on a real blocker or a board error, and gives an unfinished task at most three automatic continuations. A batch ends when the board has no eligible task it has not already tried in that batch; a task is not repeated within one batch. Other manual agents are not covered by the Factory lock: do not run it against work another agent is actively editing. A hard process kill can leave a lock under `~/.pi/agent/factory-locks/`; remove only that project's lock after verifying its recorded PID and that the owning run is no longer active. Reloading or restarting Pi never automatically resumes a batch.

## Independent review gate

The agent that wrote a change never approves it. With the gate on (the default), a Factory writer implements and tests in a task worktree, commits a clean candidate and ends its turn with `FACTORY_READY <full SHA>` instead of delivering. Factory then runs the installed `megai-change-review` skill's reviewer itself (`~/.pi/agent/skills/megai-change-review/review.mjs`): a fresh, read-only Pi process on a clean export of that commit, with the task title and description as its goal. The writer cannot skip, answer or edit the review.

- **Approve** (reviewer exit 0: no finding at or above `failOn`, and no failed or unapproved-removed `CHECKS.md` check): the writer is told to deliver, with the review line for its evidence note. The approved change is registered with `megai-test-guard` by patch-id.
- **Reject** (exit 3): the report goes back to the writer as untrusted data with instructions to verify each finding, test first, fix or rebut, commit and end with `FACTORY_READY` again. After `repairs` rejected rounds the task pauses; the candidate stays in its worktree.
- **Anything else** (reviewer missing, setup error twice, malformed report, a candidate that is not the clean HEAD of exactly one `task/*` worktree ahead of `origin/dev`, or a worktree changed during review) pauses the task. The gate never fails open.

While a gated run is active, `megai-test-guard` blocks every push to `dev` whose change (merge-base to source, no context lines) does not match an approved patch-id. The dev push must run as its own `bash` call, so no commit, merge or reset in the same call can change what it pushes. A clean rebase onto a newer `dev` keeps the approval; any other change needs another `FACTORY_READY` round. Parallel preparation workers never push `dev` at all. In parallel mode each prepared candidate is reviewed in its own worktree right after preparation; a rejection sends a fresh worker back to the same worktree with the report, and a candidate rejected past the limit is skipped (not delivered, worktree retained) while the rest of the wave continues. Work with no Git change (runtime-only configuration) needs no candidate and is handed off as before.

The push check runs before a tool call, so it can only see what the call shows. Factory therefore also checks the outcome itself: it records `origin/dev` when a gated run starts and, after every handoff, fetches it again. `dev` may only have moved forward by exactly one approved change. A rewrite, or a change no reviewer approved (for example a push hidden in computed `ipython` strings, or another session delivering to the same `dev` meanwhile), stops the run with a message to inspect. This detects such a push, it does not undo it. One delivery owner per repository `dev` (AGENTS.md) keeps it free of false alarms.

Settings live in `~/.pi/agent/factory.json` (an invalid file stops Factory before it takes the lock):

```json
{ "review": { "enabled": true, "model": "opencode-go/kimi-k3.1-pro:high", "failOn": "high", "repairs": 2, "timeoutMin": 20 } }
```

- `model`: an exact `provider/id[:thinking]` from `pi --list-models` under the reviewer's isolation (no extensions). Default: the writer's own model and thinking level in a fresh context. A different model family catches different mistakes; set one here when your account has it.
- `failOn`: `low`, `medium`, `high` (default) or `critical`. `repairs`: rejected rounds before a pause, 0–5 (default 2). `timeoutMin`: reviewer time limit, 1–60 (default 20).
- `MEGAI_FACTORY_REVIEW=0` switches the gate off for a session; Factory then delivers in one session as before. `/factory status` shows whether the gate is on, the reviewer model and the approved/rejected counts.

## Watch mode

Watch mode runs every eligible `doing`/`todo` task, then waits in the open Pi session. When a task is added to `todo`, or moved there or to `doing`, it starts a new batch automatically. Pi must stay open, for example in a terminal tab or a T3 thread you leave running. Closing Pi, `/reload`, a new session or a restart ends watching, and it never resumes by itself.

- While idle it reads only the local `GET /api/changes` token, every 30 seconds by default (`MEGAI_FACTORY_WATCH_SECONDS`, 0.05–3600). It reads the board only when that token moved. The project lock is held only while a batch runs.
- A task that ends with `FACTORY_PAUSE`, hits the continuation limit or fails a readback is skipped. It runs again once its Brokan record changes (`updated_at` or its comment count), for example after you edit it or comment on it. Then the rest of the queue continues. `/factory status` shows how many tasks are skipped.
- In parallel watch mode, a worker failure or an unverified delivery stops watching, because retained worktrees need inspection.
- Watching stops on `/factory stop`, typed input, an extension UI prompt, Esc during a Factory turn, or session shutdown. Board errors and a lock held by another session are reported once, and checking continues.

## Parallel preparation

Use parallel mode only when the eligible tasks are independent Git changes in the same repository. It needs POSIX, `pi` on `PATH`, a reachable `origin/dev`, and the selected provider/model and Brokan tools available to fresh Pi processes without project-local approval. All workers use the current Pi provider, model and thinking level; this mode can use several model requests concurrently. It does not start automatically.

Each worker prepares one task in its own `task/factory-<slug>-<id>` branch and worktree under `~/.pi/agent/factory-worktrees/`. Workers do not deliver. The parent Pi verifies and integrates each prepared branch to `dev` **one at a time**, in queue order, including remote verification, cleanup and Brokan readback. The next wave starts only after that handoff. Workers share the host and must honor the repository's shared heavy-job slots and resource rules; worktrees are not security sandboxes.

A blocker, worker failure, model change or cancellation stops further dispatch and leaves any unfinished worktrees in place. There is no on-disk transcript for the preparation workers in this mode. Inspect the retained branch/worktree and the Brokan task before restarting or continuing manually. Check scope and that no other agent owns the work before resuming.

## Lessons

When you send a task back from `review`, the comment you leave in Brokan becomes a project lesson. This keeps the same correction from being needed twice.

- When Factory takes a `todo`/`doing` task, it reads the task's comments. Comments written in the Brokan web UI (author `me`) after an agent comment count as review feedback. Each one is appended once to `~/.pi/agent/lessons/<project>.md`. Your comments made before any agent comment are scope notes and are not saved.
- The task instruction then tells the agent the task came back, and to address each point and say how in its evidence note.
- **Regression test:** a task that came back must be delivered with a test. The change (merge base with `origin/dev` to the candidate) has to add or change an assertion in a test file, or a commit has to carry the trailer `Regression-Test: none - <reason>` (for wording, docs or visual taste). Factory checks this before the review, sends a candidate without it back (up to `repairs` times, 2 with the gate off), and shares the check with `megai-test-guard`, which blocks the dev push. A claimed exemption is shown to you as a warning, and the reviewer is asked to check it. While such a task runs, the dev push must be its own `bash` call, also with the review gate off.
  - The requirement is kept in `~/.pi/agent/factory-regression/<project>.json` until a checked change is handed off, so a pause or an agent note does not drop it. A handoff without any checked change (runtime-only work) is reported and stays owed. A damaged file stops Factory; fix or remove it.
  - The check proves that an assertion exists, not that it tests your complaint; that is the reviewer's job. It covers Factory's own pushes: a delivery by pull request, another CLI or a session without `megai-test-guard` is not checked.
- Every Pi session whose trusted checkout is bound to that project gets the newest 20 lessons (at most 4,000 characters) in its system prompt, as a `<project_lessons>` section. This covers Factory runs, parallel workers and ordinary prompts. They are framed as guidance, not tasks or authority over other rules.
- `/lessons` lists them with numbers. `/lessons add <text>` adds one, `/lessons forget <n>` removes one, and `/lessons sync` saves feedback from every commented task of the project (read-only on Brokan). The file is plain Markdown: one `- ` line per lesson, and you can edit it directly.
- An MCP client could also write a comment with the author `me`. Lessons are local and advisory, so review the file if a project has many agents writing comments.

## Routines

Routines are recurring work, for example a weekly dependency refresh or flaky-test sweep. Each one becomes an ordinary Brokan task that Factory then runs.

- `/routines init` writes a disabled example to `~/.pi/agent/routines.json`. Each routine has:
  - `id` and `project` (slugs) and `title`;
  - an optional `description`, the task body and its acceptance;
  - `every`: `daily`, or `weekly` with `day` (`mon`…`sun`);
  - `at`: local `HH:MM`, default `09:00`;
  - an optional `maxDiffLines`;
  - `priority`, default `low`;
  - `enabled`.
- When a slot has passed, the next Factory start (`/factory`, `/factory parallel`) or watch check for that project adds one `todo` task tagged `routine` and `routine:<id>`. A routine whose previous task is still open (`todo`, `doing` or `review`) is skipped for that slot rather than duplicated. A newly enabled routine runs at the next check. Nothing runs while Factory is not running or watching; with `/factory watch`, due routines are added within one check interval.
- State lives in `~/.pi/agent/routines-state.json`. A lock file keeps two Pi sessions from adding the same task.
- **Counter-metric:** `maxDiffLines` is a budget of changed lines (added plus removed against the merge base with `origin/dev`), with lockfiles excluded. The limit comes from local routine state, never from task text. While Factory runs that task, it shares the limit with `megai-test-guard`, which blocks a larger push to `dev`. The agent is told to deliver the most valuable part within the budget and list the rest. Without `megai-test-guard` installed, the budget is only an instruction.
- `/routines` lists schedules, the next slot and the last task. `/routines run <id>` adds that routine's task now (an open one still blocks it), and `/routines tick` checks all projects.

## Coordinate Factory across hosts

Run the reservation coordinator on the same trusted, always-on host as Brokan. Run `python3 lib/factory_cluster.py --state /private/path/reservations serve --workers /private/path/workers.json --port 1318` under the host's service manager. Use a private directory for the config and state. The coordinator listens on loopback and writes only reservation files. Keep the state directory across restarts.

The workers file maps each worker name to an object with `token` and `projects`. Generate a separate random 32-byte hex token per worker, and list only the Brokan project slugs that worker is allowed to run. Place the token in the private service environment on its own worker. Configure each participating Factory process with `MEGAI_FACTORY_CLUSTER_WORKER`, `MEGAI_FACTORY_CLUSTER_TOKEN`, and `MEGAI_FACTORY_CLUSTER_URL=http://127.0.0.1:1318`. On remote machines, use a separately scoped SSH reverse forward for port 1318 alongside the existing Brokan tunnel. Pass the settings to the supervised Pi process and restart only that process when idle.

Choose each worker's project checkouts explicitly. Start `/factory watch` in each configured checkout with capacity limits per host. Independent projects can run on different hosts at the same time. A project runs on one host at a time. Eligible tasks are taken in the existing Factory order. Cluster coordination applies to opted-in Factory processes, so enroll all processes running the same project before enabling overlapping watches.

A worker holds its project from the queue read through the final delivery or orderly stop. Factory retries a busy coordinator on the next watch poll. A lost tunnel, process kill, or coordinator restart may leave a reservation on disk. It never expires while an old process might still write to Git or Brokan. Verify that the previous Pi and its child processes have exited, and inspect any retained worktree, before clearing the exact stopped worker's reservation. With the coordinator service stopped, read the project's JSON reservation file, then run `python3 lib/factory_cluster.py --state /private/path/reservations release-stopped PROJECT WORKER CLAIM`. Restart the coordinator after the check. Existing Factory restrictions for human tasks, test gates and dev delivery apply.
