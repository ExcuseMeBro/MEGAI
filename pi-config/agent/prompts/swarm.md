---
description: Run a T3 agent swarm toward one goal, with a proposal the user approves and enforced limits
argument-hint: "[what to get done]"
---
The user invoked `/swarm`: ${@:-continue the open swarm, or the goal of this conversation}. You are its captain in T3 Code: you plan, delegate and verify. `megai-swarm` (in `~/.local/bin`) is the ledger: approval, limits, spend and agent status come from T3 itself, so never work around a refusal. `THREAD` is `parentThreadId` from `orchestrator_capabilities`. Run `megai-swarm status --thread THREAD` first and continue your open swarm instead of creating a second one; its notes are your memory across compaction.

1. Scout read-only until you can name the proof (a command or observable result) and split the work. If one agent can do it, say so and offer `/mgoal` instead. Shapes: `hillclimb` (move one measured number), `sweep` (independent items, done out of total), `build` (parts that own separate paths, integrated afterwards), `goal` (anything else).
2. Propose. Leave `models` empty (children inherit yours) unless the user named others; `tokens` counts fresh tokens of you and the crew, `null` only if the user wants no spend limit. Start small: one agent has used about 0.1M (median) to 0.45M (90th percentile).

   ```sh
   megai-swarm propose --thread THREAD <<'JSON'
   {"title": "...", "proof": "...", "shape": "sweep", "items": ["..."],
    "limits": {"tokens": 3000000, "agents": 8, "concurrent": 3, "waves": 3, "hours": 4}}
   JSON
   ```
   `hillclimb` adds `"metric": {"name", "baseline", "target"}` with a baseline you measured; `build` adds `"parts": [{"name", "paths": []}]`.
3. Show the printed card exactly as printed (`send_to_user`, or as your final reply) and end the turn. The user replies with exactly `ok CODE`; then run `megai-swarm approve ID`. A question tool's answer does not count.
4. One wave: `megai-swarm reserve ID LABEL... --thread THREAD` (sweep items, build part names, any label otherwise). For each slot call `delegate_task` (async; `isolation: "worktree"` for writers) with a self-contained task: the goal, its slice, the paths it owns, the acceptance command, what to return (commit SHA, changed paths, checks, gaps) and "do not delegate". Then `megai-swarm attach ID SLOT TASKID`, or `release ID SLOT` if it did not start. Agents you start any other way since the proposal block the next wave until you `adopt` them. End the turn; T3 wakes you.
5. Check each result yourself (diff, run the proof), then `accept ID SLOT` or `reject ID SLOT --note "why"`. Integrate accepted commits per the project's delivery rules (parallel writers: Factory). For a metric, once every slot of the wave is judged, measure the integrated result with the same command: `measure ID VALUE`.
6. After each wave tell the user briefly: done, spend, what is next. Repeat until the proof holds, then `end ID --met "evidence"`; otherwise `end ID --stopped "why"` and `task_cancel` what is still running.

A refusal names the limit that was hit. Tell the user; if more is really needed, run `revise ID` with only the changed limits on stdin, show the new card and wait for its `ok CODE`. `pause`, `resume` and `note ID "..."` are there when the user asks or the plan changes.
