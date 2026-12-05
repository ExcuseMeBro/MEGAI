# Parallel delivery and heavy jobs on this Mac

- Keep up to five independent OpenBot Pi task sessions productive in their own
  worktrees: implementation, lightweight focused checks and read-only diff review
  may overlap on disjoint resources. Assign a single owner for each repository's
  delivery; never integrate two changes into the same `dev` concurrently.
- Compare required test commands and environments early. Heavy jobs go to the
  shared worker only in fleet mode `mac+worker` (`fleet`; section above); in the
  default `mac` mode they run here. Before starting any heavy job that must stay
  local, keep the existing `megai-task-resources mem` preflight. On
  this Mac, defer heavy work when the compressor is at least 80% of RAM
  (`compressor_bytes * 5 >= total_bytes * 4`) or used swap exceeds 80% of
  total swap (`swap.used_bytes * 5 > swap.total_bytes * 4`). These local
  thresholds replace the defaults under Memory and process bounds; use the
  reported bytes, not the helper's generic pressure warnings. If memory
  data is unavailable, defer. After the preflight passes,
  use `/usr/bin/lockf -k -t 3600 ~/.pi/agent/.mac-heavy-test.lock` followed by the
  foreground test/build command (or its task runner for setup, test and teardown).
  It waits up to an hour for a busy slot inside the turn, so the tool timeout must
  exceed wait plus run (Pi ipython `bash(..., timeout=None)`, Codex `timeout_ms`;
  a short default timeout ends the wait early), and never end the turn with the job "queued" (hosts
  such as T3 Code show only work inside the current run). Keep the lock file; only
  the running command holds the slot.
- If the slot is still busy after that wait or the preflight does not pass, do not
  poll or retry unchanged. Keep the candidate, finish lightweight checks and diff review, and
  record the exact pending gate in Brokan without moving it to `review`. In fleet
  mode `mac+worker` the shared worker is the authorized test host for this (in
  `mac` mode never `worker run`, and never switch the mode yourself); use other CI or test hosts
  only if the project's acceptance permits it;
  it must test the exact candidate with the required engine/version and full suite.
  If no such runner is available, use the next passable local slot. No reduced
  suite, early push or review status substitutes for required evidence.
