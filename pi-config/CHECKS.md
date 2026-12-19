# Checks

- `PYTHONPATH=tests python3 -B -m unittest test_captain_start test_captain_scheduler test_captain_chat.Chat.test_no_workflow` passes: Direct `start` reserves all cards, rejects incomplete test runs, bounds repairs and requires one dev approval; `plan` never claims cards (source: megai#2528)

- From repo root, `PYTHONPATH=tests python3 -B -m unittest test_captain_chat.Chat.test_pi_input test_captain_chat.Chat.test_no_workflow test_captain_chat.Chat.test_chat_approval_and_dev_delivery` passes: native Pi answers Captain without a reporting model and refuses dev delivery under active review, regression or diff gates (source: megai#2528)

Standing checks for the Pi config snapshot (`pi` branch). One line per mistake caught once.

- `node agent/extensions/megai-lean-prompt/prompt-probe.mjs --require mcp_servers` on the installed config prints `PASS`: the system prompt has `<skill_catalog>` and advertises MCP (legacy `<mcp_servers>` list or active codemode with `mcp__` namespaces; `node agent/extensions/megai-lean-prompt/probe-installed.mjs` verifies normal PASS and `-- --no-mcp` exit 1 only for missing MCP), names every model-visible skill, lists at most 12 skills in full, and stays under 80,000 chars (source: megai#1668)
- No extension under `agent/extensions/` returns `systemPrompt` from `before_agent_start` when the prompt is not already forced; prompt text is added through `systemPromptOptions.sections` (source: megai#1668)
- `extras/bin/fleet.test.sh` prints `PASS` (fake ssh): in the default `mac` mode `worker run`/`exec`/`agent start` exit 3 without connecting, and `install.sh` installs `fleet` + `worker` only as a verified pair (source: megai#1665)
- `node --test agent/extensions/megai-oppi/index.test.mjs` passes: aliases never partially normalize conflicting targets, default Bash deadlines reach the delegate stall guard, and log feedback respects the output cap and preserves measurements (source: megai#2482)
