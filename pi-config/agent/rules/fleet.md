# Fleet mode and the shared worker PC

- The user's chosen mode is `auto` (2026-12-07): heavy jobs are balanced between the worker
  and this Mac by least connections, and all run on the one that is on when the other is
  off. Check with `fleet`; if it shows another mode, the user changed it on purpose: follow it.
- One switch decides where heavy work runs: `fleet` shows it, `fleet mac`
  (built-in default when no mode is set) keeps everything on this Mac, `fleet mac+worker` adds the shared worker
  PC (`bro@100.88.5.10`, 20 CPU / 31 GB / Kiri, key-based SSH over Tailscale), and
  `fleet auto` balances the two by least connections and uses this Mac alone when the worker does not answer.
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
- `auto` mode: treat it as `mac+worker` and send every heavy job with `worker run`; never
  pick the machine yourself from load numbers. `worker run`/`exec`/`agent start` first probe
  the worker (cached 30 s) and exit 3 when it does not answer; `worker run` also exits 3
  when this Mac runs fewer heavy jobs than the worker (least connections: `worker run` jobs
  and CI tasks there, `megai-task-resources slot` jobs here; a tie goes to the worker). On
  exit 3 run the same job on the Mac at once under the `mac` rules, without asking or
  retrying the worker, and record "Mac (worker unreachable)" or "Mac (least connections)"
  with the evidence. The count only sees Mac jobs run through `megai-task-resources slot`,
  so never run a heavy job here without it. After "least connections" wait for the Mac slot
  at most 120 s (`slot -t 120`): if no slot opens (exit 75), the memory preflight defers, or
  the job cannot run on a Mac at all (Linux-only image), repeat it once with
  `worker run --no-balance`, which keeps it on the worker.
  `fleet` shows both counts and where the next job goes.
- The Mac is the primary host: agent threads, task worktrees and the Brokan
  board live here. The board runs as the LaunchAgent
  `com.github.excusemebro.brokan` at http://localhost:1317 with data in
  `~/brokan`, and agents use stdio `brokan mcp` against it (no remote
  `brokan connect`, no SSH tunnel to bro).
- Never send production secrets, `.env` files with real values or private keys
  to the worker; it receives source and test configuration only.

