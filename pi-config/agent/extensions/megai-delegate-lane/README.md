# megai-delegate-lane

An `acp_delegate` child is one lane of its parent's batch. In rpc hosts the parent's
delegate calls block (megai-rpc-hold), so a batch returns only when its slowest lane ends.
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
- blocks bash sleep polling: sleeps adding up to 30 s or more in one command, or a
  `while`/`until`/`for` loop that sleeps 5 s or more per round. Short waits
  (`until curl …; do sleep 1; done`) pass.

Top-level sessions are unchanged. Test: `node --test tests/pi-delegate-lane.test.mjs`.
