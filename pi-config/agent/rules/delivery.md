# Autonomous dev delivery: exact steps

Read before the first delivery step of a session (isolating, syncing, merging to dev,
cleaning up) and whenever uncommitted work or a busy checkout is in the way. The
STANDING APPROVAL and the CLOSED reserved list in AGENTS.md apply to every step here.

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
Up to five task sessions may run in parallel in their own worktrees on disjoint resources;
one owner integrates each repository's `dev` at a time.

## Sessions and uncommitted work (also STANDING APPROVAL)

- Uncommitted changes are never discarded, reset or stashed away: commit them. In a task
  worktree commit on its branch ("WIP: auto-saved uncommitted changes"); in the dev/main
  checkout `git switch -c wip/<date>-<slug>`, commit, `git switch dev`.
- A process writing to or holding the exact checkout you must change may be stopped: find
  its PID (`lsof +D <path>`), `kill <PID>` (`kill -9` only if it ignores SIGTERM), commit
  its leftovers, report it. A stale `.git/index.lock` with no git process may be removed.
- Never stop your own Pi process or its parent; never use broad `pkill`/`killall` by name.
  Processes that merely exist, editors or a cwd inside the repo are not blockers.
