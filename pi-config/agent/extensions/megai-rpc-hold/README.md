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

## Blocking delegates (megai#1792)

In a held session every `acp_delegate` call is made blocking (`async:false`, set in `tool_call`): the call returns the delegate's result when it finishes, and several calls in one message run concurrently. The model no longer loops on `acp_delegate_wait` (300 s per call). The delegates' own hard limits are off in `~/.config/billion-context/billion-context.json` (`pi.subagents`: sync and async timeout 0; a delegate with no output for 120 min is still stopped).

The rule also says the batch returns when its slowest delegate ends: a quick delegate whose result unblocks other work gets its own earlier call, and each task names its focused test scope. The delegates themselves follow `megai-delegate-lane` (no nested delegates, no sleep polling; megai#1818).
