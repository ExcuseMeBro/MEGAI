---
description: Set and track a measured or outcome goal with approved budget and limits (Claude and Codex keep /goal for their built-in)
argument-hint: "[goal | status | pause | resume | end]"
---
The user invoked `/mgoal`: ${@:-status}. `megai-swarm` (in `~/.local/bin`) stores goals for this T3 Code thread and others.

- `status` or nothing: run `megai-swarm status --thread THREAD` (`parentThreadId` from `orchestrator_capabilities`; drop the flag only if the user asks for every thread) and report it in the user's language. `pause`, `resume`, `end`: run the matching subcommand on the named goal (ask which if several are open).
- A new goal: name the proof. A metric goal moves a measured number, so measure the baseline first with a command you can repeat; an outcome goal names the result that proves it. Then propose it as shape `goal` (or `hillclimb` when each round must beat the last), show the card and wait for `ok CODE`, exactly as steps 2 and 3 of `~/.pi/agent/prompts/swarm.md`.
- Work toward it yourself. Delegate only through the ledger (`reserve`, `attach`, `accept`/`reject`, steps 4 and 5 there). Record each measurement with `measure ID VALUE`, and close with `end ID --met "evidence"` only when the proof really holds.
