# git coworktree (copy-on-write worktrees)

- `git coworktree add` takes the options of `git worktree add`. Where the filesystem can
  clone (APFS, btrfs, XFS with reflink; git 2.36+) and the new path is on the same volume
  and not sparse, it shares disk blocks with the checkout it runs in; otherwise it is a
  plain full-size `add`. Run it inside the project's dev checkout. List, remove and
  prune stay plain `git worktree`.
- It copies no uncommitted changes and no untracked files, except the ignored entries
  that the source worktree's root `.worktreeinclude` (gitignore syntax) lists. Nothing is
  overwritten; an existing destination is skipped with a `notice:` line.
- Missing tool (another machine, the worker PC): run `git worktree add` with the same
  arguments, say so in the report, and run nothing else from this file.
- Failed `add`: look at the path, the branch and `git worktree list` before anything
  else. An error plain git gives too (branch or path exists) is not a coworktree failure:
  pick a new branch or path. Otherwise clear only this run's own leftover (below) and run
  `git worktree add` at a fresh path, and say so in the report. Never pass `--force` or
  `-f` to `add`; removing a worktree follows AGENTS.md step 6.
- Leftover after a failed `add` (macOS, upstream issues #6 and #8): a directory that this
  `add` created and `git worktree list` does not show. Remove only that verified path:
  `chflags -R nouchg <path>` and `chmod -R u+w <path>`, then `rm -rf <path>`. A listed
  worktree that holds a read-only (0555) directory needs `chmod -R u+w <path>` before
  `git worktree remove`; `--force` alone fails.
- An `add` interrupted (Ctrl-C, timeout, killed) after git made the worktree keeps it
  registered and clean, but with included entries missing or an untracked
  `.coworktree-<hash>/` staging directory. Run `git coworktree include <path>`: it
  places what is missing and removes the staging directory.
- `.worktreeinclude`: do not add one unless the task asks. A local `.env` with dev values
  the source already holds is fine; never production credentials. Never list `.venv`, or
  build output and caches that hold absolute paths. Cloned `node_modules` may not match
  the new branch's lockfile: run the project's frozen install before relying on it.
- Measure saved space with `df`; `du` counts every clone in full.
- Pinned at v0.1.1 in `~/.local/bin`. Never auto-update it. Update only from a GitHub
  release whose archive passes `gh attestation verify -R dwisiswant0/git-coworktree`.
