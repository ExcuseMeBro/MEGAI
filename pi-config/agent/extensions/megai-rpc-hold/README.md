# megai-rpc-hold

rpc hosts (T3 Code) show only the work done inside a run. A background `acp_delegate`
run reports back through a later turn that the host does not show, so the run looks
finished while the work silently stops (megai#1686).

In rpc mode (`MEGAI_RPC_HOLD=1` forces it on in any mode, `=0` turns it off):

- the system prompt gets an `rpc_host` rule: wait for what you started inside the turn
  (delegates via `acp_delegate_wait`, busy locks or slots with a blocking wait; heavy jobs via `megai-task-resources slot -- CMD`);
- async `acp_delegate` runs started in the current run are tracked from their tool
  results (`details.kind = "delegate"`, `runId`, `status`) and completion notices;
- if the model tries to end the run while one still runs, the run continues with a
  visible `megai-rpc-hold` message asking for `acp_delegate_wait`.

Bounds: 3 nudges in a row without a delegate tool call in between, 120 per run. A new
prompt never holds for runs started earlier. TUI and print modes are unchanged.
`bash()` jobs of the ipython tool are held by the ipython extension itself.

Test: `node --test tests/pi-rpc-hold.test.mjs`.

## Background delegates in bounded wait slices (megai#1819, replaces megai#1792)

megai#1792 made every `acp_delegate` call blocking (`async:false`). One call then held the parent for 10–80 min: Pi delivers the user's steering messages only after the current tool calls finish, so they went unread, the run showed no progress, and Stop killed the sync child (SIGTERM, exit 143) with its uncommitted work (thread fe1daeb1, 2026-12-07: two lanes lost this way).

Now, in a held session:

- `acp_delegate` is forced to `async:true` in `tool_call`: it returns the runId at once, and the background child survives Stop;
- `acp_delegate_wait` gets `timeout: 180000` when its timeout is missing or outside 60–180 s, so each wait returns within 3 min and queued user messages are read between slices;
- a wait that ends with the run still going has its "Do NOT keep waiting" text replaced with "handle new messages, then wait again; do not end the turn";
- a wait on a still-running run from an earlier request (one that survived Stop) joins the hold.

## Stuck delegates surface in minutes (megai#1821)

A healthy delegate can run for an hour; a hung one (dead model stream, frozen process, a tool past its timeout) must not. At the end of each wait slice the hold reads the delegate's own files in `<tmpdir>/acp-delegate/` (billion-context 0.1.217: `<runId>.session.jsonl`, appended at every message end, and `<runId>.activity`, one line per tool step) and finds the step it is in:

- tool calls of its last assistant message without a result: budget = their largest `timeout` + 2 min, or 30 min when one has no timeout;
- otherwise waiting on the model: budget 10 min (216 earlier runs: the longest healthy gap was 411 s, a 429 retry).

A live run's wait result shows "Last progress N min ago; now <step>". A run with no file write for longer than its budget is reported STUCK (idle time, budget, last step): the model is told to `acp_delegate_cancel` it, resume it once with `resumeFrom`, and otherwise finish the work itself or tell the user; the run leaves the hold, so it no longer keeps the turn open. Before each wait the slice is cut to the run's remaining budget + 10 s (at least 30 s), so a hang surfaces within about 30 s of its budget (about 10.5 min for a model stall), and a wait on a run that is already stuck is blocked with the same report. A run with a non-empty `<runId>.out` has finished and is never stuck. Missing or unreadable files change nothing (fail open). Real rpc E2E (delegate frozen with SIGSTOP while waiting on the model, model budget 20 s): reported STUCK after 28 s, cancelled, resumed once, answered. `MEGAI_DELEGATE_STALL_MODEL_MS`, `_GRACE_MS` and `_TOOL_MS` override the budgets.

The delegates' own hard limits stay off in `~/.config/billion-context/billion-context.json` (`pi.subagents`: sync and async timeout 0; a delegate with no output for 120 min is still stopped).

The delegates themselves follow `megai-delegate-lane` (no nested delegates, no sleep polling; megai#1818).
