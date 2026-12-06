# megai-delegate-lane

An `acp_delegate` child is one lane of its parent's batch. In rpc hosts the parent runs
lanes in the background and waits for them in bounded slices (megai-rpc-hold), so its turn
ends only when its slowest lane ends.
Measured on 79 lanes (2026-12-05..07): spawn overhead 0.55 s, lane time median 17 min,
p90 58 min. The time went to nested reviewer delegates (5–7.6 min each, some resumed after
a failure), sleep polling (760 s in one lane) and the full E2E suite rerun 5–6 times after
single failures (megai#1818).

Active only in a delegated child: billion-context sets `PI_ACP_DELEGATE_DEPTH` ≥ 1 on the
child process (`MEGAI_DELEGATE_LANE=1` forces it on, `=0` turns it off). It:

- adds a `delegate_lane` prompt section: do the work yourself, rerun only failing tests and
  the full required suite once (`worker run --once --ref SHA` for a gate that already
  passed), wait for jobs in one bounded foreground call, end with a short report;
- blocks `acp_delegate` and `acp_delegate_wait` (`acp_delegate_cancel` stays);
- blocks bash sleep polling: foreground sleeps adding up to 30 s, an open-ended
  `while`/`until` poll sleeping 5 s or more per round, a round of 30 s, or a counted `for`
  loop sleeping 120 s or more in total. Short bounded polls for an external system (7 × 15 s
  waiting for a deployer) and backgrounded heartbeats (`sleep 90 &` inside a job) pass;
- blocks the 4th run of the same full heavy suite in a lane: any unfiltered test runner
  shipped with `worker run`, or a Playwright/e2e runner or e2e/worker/gate/CI script run
  locally (a script is the same suite from any directory). Focused runs (`--grep`, `-g`, `-k`,
  `-run`, `--last-failed`, a test file, one Go package) and `worker run --once` are not counted;
- blocks the 4th `worker logs`/`status`/`jobs` poll of the same job (`worker logs JOB -f`
  is a wait and passes): use `worker wait JOB`, or save a finished job's log once.

Replayed on the 79 recorded lanes (2026-12-05..07) it would have blocked 60 nested delegate
calls, 1 sleep poll (50 × 20 s), 8 repeated log polls and 2 suite reruns, with no block on
the bounded deploy polls or job heartbeats. Most E2E reruns there were staged per commit
through shell variables, which no command filter sees; the prompt rule covers those.

Top-level sessions are unchanged. Test: `node --test tests/pi-delegate-lane.test.mjs`.
