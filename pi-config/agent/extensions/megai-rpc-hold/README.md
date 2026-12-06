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

The delegates' own hard limits stay off in `~/.config/billion-context/billion-context.json` (`pi.subagents`: sync and async timeout 0; a delegate with no output for 120 min is still stopped).

The delegates themselves follow `megai-delegate-lane` (no nested delegates, no sleep polling; megai#1818).
