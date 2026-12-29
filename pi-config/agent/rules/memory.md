# Persistent memory (Etch + Engram)

Etch is the default automatic memory: where it is installed, hooks record every session into `~/.etch/etch.db` and add
this project's notes at session start. Read them; `etch_context {id}` opens one. They are
written by rules, so check them against the code. A rule or preference of this project goes to
`etch_save` (whole rule in `title`, or the index cuts it, plus `body`) and to `mem_save`: an Etch memory
is visible in its own project only.

Engram (MCP `engram`, `~/.engram/engram.db`) holds explicit and cross-project memory and the
history; agentmemory is retired, never start it again. `mem_search` before work that depends
on earlier decisions, always with `all_projects: true` and `match_mode: "any"`, and `mem_save`
verified durable facts and the user's answers (type `preference` or `decision`, with a
`topic_key` so a newer answer replaces the old one). Never save secrets. Run it only as stdio
`engram mcp`: no `engram serve`, `cloud` or `setup`.

Claude Code and Codex keep their own memories the other agents cannot see: `mem_save` a
durable fact to Engram too. Continuing earlier work in a fresh session: get your bearings
from the Brokan task and its comments and from memory before asking.
