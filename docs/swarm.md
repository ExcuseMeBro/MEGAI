# Goals and swarms (`/swarm`, `/mgoal`)

A T3 Code thread acts as captain: it proposes a plan with limits, waits for your `ok CODE`, then runs
waves of `delegate_task` agents and checks each result. `/mgoal` is the same with no crew by default
(`/goal` stays the built-in of Claude Code and Codex). Works from desktop and mobile on the T3 machine.

```text
/swarm Move the remaining 12 screens to the new table component
/mgoal test suite under 60 s
megai-swarm status            # goals, limits, spend, agents (--all includes ended, --thread one captain)
```

## What the ledger enforces

| Rule | Source of truth |
| --- | --- |
| Approval only by a whole message you typed after the proposal (`ok CODE`, nothing else); new limits need a new one | T3 messages, `createdBy: user` |
| Spend: fresh tokens (uncached input + output) of the captain and crew; unfinished agents are assumed to cost the swarm's average (150k at first), and so is a finished one without usage data | T3 turn usage |
| Agents in total, at once, waves, hours, allowed models | ledger + T3 task status and child model |
| No next wave while a result is unjudged, an agent runs a wrong or unverifiable model, or one started since the proposal is outside the ledger | T3 tasks |
| Only the owning thread reserves. A metric is measured after each judged wave; a hillclimb stops after two waves without a new best; `met` needs the target after the last wave | ledger |
| Sweep and build are `met` only when every item or part was accepted; build parts may not share paths | ledger |

Limits are checked before each wave. They cannot stop an agent that is already running, so one wave can
overshoot the spend limit; and T3 itself does not call the ledger, so a captain that ignores its
instructions can still start agents. Those show up as untracked and block the next wave.

Not covered: cloud machines per agent (crew runs on this Mac and its worker), a web dashboard, and
money amounts (limits are in tokens). State: `~/.local/state/megai-swarm/`. The database read is T3's
internal `statev2.sqlite`; if an update changes it, the ledger refuses new waves instead of guessing.
