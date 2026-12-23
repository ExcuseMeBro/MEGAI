# Autonomous dev delivery: exact steps

Read before the first delivery step of a session (isolating, syncing, merging to dev,
cleaning up) and whenever uncommitted work or a busy checkout is in the way. The STANDING
APPROVAL and the CLOSED reserved list in AGENTS.md apply to every step here.

1. Isolate: a task-owned worktree on `task/<slug>` from the newest dev (`git fetch
   <remote>`, `git coworktree add -b task/<slug> <path> <remote>/dev`; if `git coworktree`
   is missing or fails, or before any `.worktreeinclude`, read
   `~/.pi/agent/rules/coworktree.md`). Never edit source in the dev/main checkout or in
   another task's worktree. `<path>` is always `~/.t3/worktrees/<repo>/<slug>`, where
   `<repo>` is the main checkout's folder name. Extra clones and backups go under
   `~/.t3/worktrees/` and `~/.t3/backups/` too. Never create any of them beside or inside
   a project folder: they clutter the user's projects directory.
2. Verify per AGENTS.md, fix failures at their cause, commit on the task branch.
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
7. One Brokan note when a task exists (SHA, push, cleanup, proof), status `review`, report
   once and stop.

Branches the user asks to merge get the same flow. Unrelated commits on dev are normal.

## Harness or Factory (dev only)

Use Harness for ordinary tasks: the steps above, with `megai-deliver task/<slug>` for
steps 3–6 when installed and compatible with project gates. All invocations share one
lock per Git common directory. Separate clones and manual pushes do not share it.

For parallel writers on one change or coupled changes across contracts (e.g. API +
client), use Factory instead of manual steps 3–6. Keep existing project delivery
restrictions, approval boundaries and required checks. If an active Pi session gate
owns delivery, use its guarded route, never bypass it. One lead owns integration:

1. Combine committed slices in the lead's task worktree. Fetch and sync with remote
   dev before review; preserve already published slice tips by merging if needed.
2. Follow verification.md and megai-change-review on that combined commit. Record
   the full SHA and verdict (or the explicit unavailable exception); never label a
   self-review independent. After review fixes, link the reviewed SHA to the final
   SHA with regression proof; repeat review only per verification.md. A new base
   or added slice needs fresh evidence, never the previous verdict.
3. From the dev checkout run
   `megai-deliver --remote <remote> --factory <FULL_SHA> task/<slug> --verify <COMMAND> [ARG ...]`.
   Supply the trusted final project suite as argv (including worker/slot and CI proof
   wrappers when required), never a ticket command. It runs once in the task worktree
   under the lock, not again before queueing. Allow up to 1h each for lock and suite.
   Failed checks: fix and verify. Stale SHA or push race: sync and requeue from 1.
   Do not downgrade to manual push. Exit 5 means delivered: finish cleanup only.
4. Confirm each slice is included before cleaning its own worktree and branch.
   On the existing card report final SHA, review, suite, CI gaps and cleanup once.
   Keep only reusable decisions in Engram per memory.md, not a second task log.

## Sessions and uncommitted work (also STANDING APPROVAL)

- Uncommitted changes are never discarded, reset or stashed away: commit them. In a task
  worktree commit on its branch ("WIP: auto-saved uncommitted changes"); in the dev/main
  checkout `git switch -c wip/<date>-<slug>`, commit, `git switch dev`.
- A process writing to or holding the exact checkout you must change may be stopped: find
  its PID (`lsof +D <path>`), `kill <PID>` (`kill -9` only if it ignores SIGTERM), commit
  its leftovers, report it. A stale `.git/index.lock` with no git process may be removed.
- Never stop your own Pi process or its parent; never use broad `pkill`/`killall` by name.
  Processes that merely exist, editors or a cwd inside the repo are not blockers.
