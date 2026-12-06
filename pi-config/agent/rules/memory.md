# Persistent memory (Engram) and session history (Beacon)

Engram (MCP server `engram`, database `~/.engram/engram.db`) is the default shared
memory for Pi, Claude Code and Codex; agentmemory is retired, never start it again.
Use `mem_search` before work that depends on earlier decisions (add `all_projects=true`
when the current project has no match) and `mem_save` for verified durable facts. Never
save secrets. Run it only as stdio `engram mcp`: no `engram serve`, `cloud` or `setup`.

Beacon (MCP server `beacon`, log `~/.beacon/endpoint/logs/runtime.jsonl`) runs beside
Engram as the local, read-only session history of Pi, Claude Code and Codex. Use its
`search_activity`/`summarize_activity` for what an earlier session actually did
(commands, files, errors, tokens); verified conclusions still go to Engram, which stays
the only durable memory. Beacon stays local: never `beacon endpoint connect`,
`beacon mcp connect`, `beacon share`, `beacon login` or `memory evaluations run`, and
keep `BEACON_TELEMETRY=0`, `BEACON_INTEL=0`.

Claude Code and Codex also keep their own memories, which the other agents cannot
see: when you save a durable fact there, `mem_save` it to Engram too. Continuing
earlier work in a fresh session: get your bearings yourself from the Brokan task and
its comments, Beacon `summarize_activity` for the repo, and Engram, before asking.

