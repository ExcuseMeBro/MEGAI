# Fleet: where heavy jobs run

- One switch, `fleet` (`mac`, `mac+worker`, `auto`), set only by the user. The current
  choice is `auto`; if `fleet` shows another mode the user changed it on purpose: follow it.
- `mac`: everything runs here. `worker run`/`exec`/`agent start` exit 3.
- Remote eligibility: both the job and its complete upload (source, environment, build
  recipe and arguments) must be approved for worker use. Prefer a reviewed `--ref SHA`
  over the working tree. Keep signing, confidential data, secrets and unverified payloads
  local; never submit them even when local capacity is zero.
- `mac+worker`: portable heavy tests, builds, type-checks and installs go through
  `~/.local/bin/worker` in every project and agent; the Mac keeps editing, git, light
  checks and Mac-only work (Xcode/simulator, emulator, local browser). If `worker status`
  fails, run the job here and report it. Read `~/.pi/agent/rules/worker.md` before the first
  `worker run` of a session.
- `auto`: treat it as `mac+worker`; send eligible heavy jobs with `worker run` and never pick
  the machine from load numbers yourself. `worker` probes the worker (cached 30 s) and
  routes by job counts, CPU and the live Mac RAM budget (ties go to worker). On routing
  exit 3, run the same gate here under a slot. If that placement no longer fits, send a
  portable job once via `worker run --no-balance` when the worker is available. Never
  replay a started job on a test failure. Record host and reason with the evidence.
- Acceptance evidence is the run on the candidate's full SHA with the project's required
  engine/version; a database the suite needs runs inside the job, never shared or
  production data. Record "worker" and the job name, or "Mac".
- Never send production secrets, `.env` files with real values or private keys to the worker.
- The Mac is the primary host: agent threads, task worktrees and Brokan live here
  (LaunchAgent `com.github.excusemebro.brokan`, http://localhost:1317, data `~/brokan`).
  Use stdio `brokan mcp`, never a remote `brokan connect` or SSH tunnel.

## Heavy jobs on this Mac

- Check `~/.local/bin/megai-task-resources capacity` (slot budget; no process arguments). On this 64 GiB Mac,
  defer new local heavy jobs at 60 GiB of used memory (app, wired and compressed pages;
  file cache is reclaimable and does not count), critical OS pressure or missing data.
  Stored compressed bytes and swap history alone are not vetoes. Below the limit allow one job under warning or near the limit;
  otherwise allow one per 3 GiB headroom up to the configured slot count. This is an
  admission threshold, not a hard cap on running processes. Never kill other sessions.
- Use one bounded foreground `~/.local/bin/megai-task-resources slot -t 3600 -- CMD [ARGS...]`
  for local work. Every Mac slot rechecks live capacity, including the first. Mac-only
  jobs (Xcode, signing, local devices) wait here; never move keys to the worker. Keep the
  timeout above slot wait plus run (at most 2 h); do not poll or take slot locks directly.
- Up to five independent task sessions may run in parallel in their own worktrees on
  disjoint resources; one owner integrates each repository's `dev` at a time. Set the
  JVM `-Xmx` at most 3g with `--no-daemon --max-workers=2`, emulators `-memory 2048`.
- If neither host can admit the job (slot timeout 75), do not poll or retry unchanged.
  Keep the candidate, finish lightweight checks and diff review, and record the
  exact pending gate in Brokan without moving it to `review`.
