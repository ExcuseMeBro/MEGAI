# Parallel delivery and heavy jobs on this Mac

- Keep up to five independent OpenBot Pi task sessions productive in their own
  worktrees: implementation, lightweight focused checks and read-only diff review
  may overlap on disjoint resources. Assign a single owner for each repository's
  delivery; never integrate two changes into the same `dev` concurrently.
- Compare required test commands and environments early. Heavy jobs go to the
  shared worker only in fleet mode `mac+worker` or `auto` (`fleet`; section above); in the
  default `mac` mode they run here. Before starting any heavy job that must stay
  local, keep the existing `megai-task-resources mem` preflight. On
  this Mac, defer heavy work when the compressor is at least 80% of RAM
  (`compressor_bytes * 5 >= total_bytes * 4`) or used swap exceeds 80% of
  total swap (`swap.used_bytes * 5 > swap.total_bytes * 4`). These local
  thresholds replace the defaults under Memory and process bounds; use the
  reported bytes, not the helper's generic pressure warnings. If memory
  data is unavailable, defer. After preflight, run the bounded job or its task runner
  in the foreground: `~/.local/bin/megai-task-resources slot -t 3600 -- CMD [ARGS...]`.
  The helper rechecks memory for slots 2–N. Keep workers in the foreground job's
  group, or have their runner handle cancellation and wait for them to stop.
  Never call `lockf` on the slot lock files yourself (the action boundary blocks it,
  megai#1731); keep all lock files.
  Set a bounded tool timeout above the slot wait plus run (bash tool `timeout`, Codex
  `timeout_ms`; at most 2 h in total, never unbounded); never end the turn with the job
  "queued". Exit 75 means no slot was obtained before the deadline if the helper printed a
  timeout. Shorten the slot wait (`-t 900`) when the job itself is long.
- If the slot is still busy after that wait or the preflight does not pass, do not
  poll or retry unchanged. Keep the candidate, finish lightweight checks and diff review, and
  record the exact pending gate in Brokan without moving it to `review`. In fleet
  mode `mac+worker` or `auto` the shared worker is the authorized test host for this (in
  `mac` mode never `worker run`, and never switch the mode yourself); use other CI or test hosts
  only if the project's acceptance permits it;
  it must test the exact candidate with the required engine/version and full suite.
  If no such runner is available, use the next passable local slot. No reduced
  suite, early push or review status substitutes for required evidence.
