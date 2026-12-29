# Persistent memory (Engram)

Engram (MCP `engram`, `~/.engram/engram.db`) is the shared durable memory for Pi, Claude
Code and Codex; agentmemory is retired, never start it again. `mem_search` before work that
depends on earlier decisions, always with `all_projects: true` and `match_mode: "any"`, and
`mem_save` for verified durable facts and the user's answers (type `preference` or `decision`,
with a `topic_key` so a newer answer replaces the old one). Never save secrets. Run it only as stdio `engram mcp`:
no `engram serve`, `cloud` or `setup`.

Claude Code and Codex keep their own memories the other agents cannot see: `mem_save` a
durable fact to Engram too. Continuing earlier work in a fresh session: get your bearings
from the Brokan task and its comments and from Engram before asking.
