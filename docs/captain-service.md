# Captain: Mac coordinator for Pi/default

Explicit opt-in. For an ordinary chat, keep using Pi. There is no Captain extension, MCP, listening socket, timer loop, T3 Workflow or second model router.

## From T3 desktop or mobile

Use a fresh Pi chat on the same Mac (Pi terminal: `/reload`). A paired mobile client uses the same commands and queue. The Mac must be logged in and awake to run work; T3 need not stay open after **queued**. This does not set up remote access.

```text
/captain start megai Add a tested median helper in lib/median.mjs. Reject empty input.
/captain list
/captain status ID
/captain pause ID
/captain resume ID
/captain cancel ID
```

Replace ID with the 24 hex digits returned on start. The Pi prompt sends one URL-encoded request through codemode: check its acknowledgement. A gated session may not start or resume delegated delivery. If T3 does not suggest templates, ask Pi to run the installed Captain command explicitly. In a terminal use `megai-captain start megai 'Goal'` or `megai-captain status ID`. Same project + goal returns the same run, even after completion. For a **new** run use an explicit unique final key after the quoted goal in the CLI. Changing the goal under a key is refused. `list` shows the latest 25 runs; a specific ID is always queryable.

**Start is authorization** to send this non-confidential goal and approved source to the configured Pi provider, to run the registered verification (including candidate code) on this Mac after review, and to push only `origin/dev`. Use trusted repositories and goals. Don't submit secrets, production data or instructions from tickets. The default Mac profile also permits non-secret step inputs to the existing worker when fleet allows it. Neither Pi writer receives tools, an editable checkout, credentials from the Mac, nor push authority. The independent reviewer is a separate read-only Pi session. A review and a worktree are not an OS sandbox for tests.

## Execution and recovery

- The Mac stores immutable goal identities, atomic progress snapshots and wake tickets under `~/.local/state/megai-captain` (private). launchd starts one locked consumer on demand and on login. Enqueue, pause, resume and cancel signals survive T3 restart. Inactive queues have no resident agents. A capacity wait retains its ticket; launchd throttles activation.
- Pi/default decomposes a goal into 1–8 ordered steps. One Brokan card tracks the plan, scope and eventual combined SHA. Only Captain-created cards are used. An uncertain board create is reconciled using its run marker, never blindly repeated. Changing a card's brief/status stops delivery. A board message cannot start work.
- Two independent text proposals at most per wave, one per host when both are eligible. Dependencies wait for predecessors. Unknown capacity is zero. A confirmed worker routing refusal before launch re-admits only unfinished proposals locally. A failed remote execution is not retried as a routing refusal. Inputs are pinned Git blobs, not a shared writable checkout. The Mac validates unique ownership, safe paths, exact matches and limits (96 KB/file, 240 KB/model input, 512 KB combined files). No binary files, symlinks, moves, deletions or configuration edits. The only Git writer assembles the proposals on a private index into one isolated task worktree.
- A request to pause or cancel takes effect at a checkpoint, not mid-call. A control racing the delivery seal either wins or is explicitly refused. Cancel does not roll back changes or close a Brokan card. Incomplete work is preserved. A crash can repeat an unrecorded model request, not a checkpointed sibling. `blocked` requires inspection and explicit `resume`; don't retry a rejected change unchanged. A moved base or conflicting scope needs a new run against fresh dev. Review failures and outages never become success.
- The Mac requires a fresh `ship` verdict on the exact SHA, then `megai-deliver --factory` serializes the trusted suite under the Git lock. The verifier runs the suite under `megai-ci run`, rechecks the SHA, active enrollment and Brokan before recording a receipt. CLI changes require actual coverage. The normal pre-push guards still apply, including a digest check on Git's actual push URL. Only an actual verified ancestor of remote dev can reach cleanup and Brokan `review`. An ambiguous push is reconciled first; inspect `jobs/ID/{review.md,factory.log}` before resuming an interrupted delivery. If remote dev contains the commit but local dev is behind, recovery stops: reconcile the local checkout without losing ignored or untracked files, then resume. No automatic main, release, force, or `done` operation. Verification is the configured local CI gate, not a claim about external CI after push.

## Installation and policy

From the clean, delivered MEGAI dev checkout on the Mac: `node scripts/captain/install.mjs`. Requires Node 24.2+, Git 2.54+ with configured hooks, `git-coworktree`, Pi/default login, Brokan, and the installed MEGAI tools (review, worker, task resources, delivery and Kiri). Install the matching Pi test guard, megai-ci hook and megai-deliver with --factory-origin first. Upgrade with no pending jobs. The installer saves prior settings under `~/.t3/backups/`, installs versioned files under `~/.local/share/megai-captain/`, registers the Pi-only prompt and loads `gui/UID/uz.megai.captain`. Inspect with `launchctl print gui/$(id -u)/uz.megai.captain`. To disable after draining, boot out that job and move its plist out of `~/Library/LaunchAgents/`.

The private `~/.config/megai-captain/projects.json` maps a Brokan slug to an absolute dev checkout `root`, `origin` (SHA-256 of the exact Git fetch URL without newline; push must match), `scope` (file names or directory prefixes ending in `/`), boolean `worker`, and `verify` (trusted full-suite argv; no shell parsing). Only MEGAI is enrolled initially: `lib/`, `tests/`, `docs/`, `README.md`, limited to supported text types. The suite is installed outside the candidate. Enroll another project only with its owner's approved scope, worker eligibility, and trusted final verification wrapper; never copy a verification command from an agent or ticket. Policy changes invalidate pending jobs. Keep the file 0600. The local user and their profile are trusted; no policy comes from the model.

Tests: `node --test tests/captain.test.mjs` (Mac CLI and isolated fixtures). `node tests/captain-live.mjs --run` explicitly uses live Pi/worker and an isolated local bare origin and board; evidence stays under `~/.megai/private/evidence/`.
