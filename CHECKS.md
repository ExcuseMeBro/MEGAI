# Checks

- `/usr/bin/python3 -B tests/agent_sync.py AgentSyncTest.test_check_writes_nothing` passes on macOS without Python bytecode in the temporary home (source: megai#1692)
- `/usr/bin/python3 -B tests/task_resources.py SlotTests.test_cancelled_runner_keeps_slot_until_its_child_stops` passes: TERM reaches the runner child and its slot remains held while the child drains (source: megai#1692)
- `/usr/bin/python3 -B tests/task_resources.py SlotTests.test_hard_host_timeout_drains_isolated_job` passes on macOS: a host SIGKILL does not release the slot before the isolated job has stopped (source: megai#1692)
- `/usr/bin/python3 -B tests/task_resources.py SlotTests.test_runner_error_keeps_slot_while_same_group_child_finishes` passes on macOS: runner exit 37 does not release the slot before its worker stops (source: megai#1692)
- The isolated-job SIGKILL regression verifies the worker was reparented to PID 1 before killing the host launcher; the foreground runner must still hold the slot until the worker exits (source: megai#1692)
- `/usr/bin/python3 -B tests/task_resources.py SlotTests.test_cancelled_runner_waits_for_isolated_worker` passes: a runner supervising a separate session handles TERM and holds the slot through worker exit (source: megai#1692)
- `/usr/bin/python3 -B tests/task_resources.py SlotTests.test_slot_stays_held_when_group_signal_is_denied` passes: a kernel permission denial does not release a live group's slot (source: megai#1692)
- `pi-config/extras/bin/fleet.test.sh </dev/null` passes, including `auto` with the worker down: `worker run`/`exec` exit 3 within 5 s so the job falls back to the Mac (source: megai#1740)
- `bash pi-config/agent/skills/megai-change-review/test-sleep.sh` passes: a hung reviewer is stopped after `--timeout-min` and the review exits 4 even if it printed a ship report, and one stopped after a sleep (wall clock ahead of the monotonic clock) gets exactly one fresh attempt (source: megai#1731)
- `node --test tests/pi-action-boundary.test.mjs` passes: a direct `lockf` on `~/.pi/agent/.mac-heavy-test*.lock` (bash) is blocked with the `megai-task-resources slot` hint (source: megai#1731)
- `bash pi-config/agent/skills/megai-change-review/test-sleep.sh` passes the provider-quota cases: a 429 from the reviewer's provider prints its message and gets one attempt on `--fallback-model`, never a silent "malformed" exit (source: megai#1790)
