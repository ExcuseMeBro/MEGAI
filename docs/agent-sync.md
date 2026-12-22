# Agent sync: Pi → Claude Code and Codex

`megai-agent-sync` makes Claude Code and Codex follow the same working setup as
Pi. Pi's `~/.pi/agent` is the single source; the other two are generated from it.
Change rules, skills, prompts or MCP servers in Pi, then run the sync again.
Triggered rules stay in `~/.pi/agent/rules/` and are read from there; the sync
refuses to render when AGENTS.md names a rule file that is not installed, so copy
new `pi-config/agent/rules/*.md` files there first.

```bash
python3 scripts/install_agent_sync.py --sync   # install from this repo and sync
megai-agent-sync --check                        # list pending changes, write nothing
megai-agent-sync                                # apply
megai-agent-sync --codex-home DIR               # Codex lives outside ~/.codex
megai-agent-sync --no-codex                     # leave Codex alone
```

`$CODEX_HOME` is not read, because an agent session can carry a private one; name the folder instead.
`install_agent_sync.py --sync` passes both options on.

The installer copies `scripts/agent_sync.py` to `~/.local/bin/megai-agent-sync`,
`scripts/megai_notify.py` to `~/.local/bin/megai-notify`
and `scripts/agent-hooks/{test-guard,action-boundary,tgrep-guard}.mjs` to `~/.local/share/megai-agent-hooks/`.
It also installs `scripts/agent-hooks/no-coauthor.sh` as `~/.claude/hooks/no-coauthor.sh` and the push
gate: `scripts/megai_ci.py` as `~/.local/bin/megai-ci`, its shim as `~/.local/share/megai-ci/pre-push`,
and the two `hook.megai-ci.*` keys in the global Git config (Git 2.54+ runs hooks named there; older
Git ignores them, and the installer says so).
The installer also copies the OpenCode guard (see [OpenCode](#opencode)).
Both commands are idempotent; a second run prints `in sync`.

## OpenCode

OpenCode gets the guards only, not the rules, skills or MCP sync.
`scripts/agent-hooks/opencode-guard.js` is installed as
`~/.config/opencode/plugins/megai-guard.js` (always `~/.config`, not `XDG_CONFIG_HOME`), a folder
OpenCode loads on its own. It imports
the same live `megai-action-boundary` and `megai-test-guard` as the other agents:

- A reserved action asks through an OpenCode permission request, also in a session that allows
  everything (T3 Code full access). Rejecting it, or running without anyone to ask
  (`opencode run`), leaves the command unrun; `opencode run --auto` approves it.
- A broad process stop and a test-weakening dev push are refused.
- There is no "you just asked for this push" exception: a reserved push always asks.
- Only the agent's `shell` tool and Brokan deletes are checked.

## What is synced

| Pi source | Claude Code | Codex |
| --- | --- | --- |
| `AGENTS.md` + `APPEND_SYSTEM.md` | `~/.claude/CLAUDE.md` (generated) | `~/.codex/AGENTS.md` (generated), `project_doc_max_bytes = 65536` |
| skills enabled in `settings.json` | symlinks in `~/.claude/skills` | symlinks in `~/.codex/skills` |
| `prompts/*.md` | `~/.claude/commands/*.md` (`$ARGUMENTS`) | `~/.codex/skills/<name>/SKILL.md` |
| `mcp.json` servers | added with `claude mcp add-json -s user` | appended to `config.toml` |
| `megai-test-guard` extension | `PreToolUse` hook (`Bash`) | `PreToolUse` hook, trusted |
| `megai-action-boundary` extension | `PreToolUse` hook (`Bash`, Brokan deletes): `ask` | `PreToolUse` hook, trusted: `deny` |
| `tgrep` extension (search policy) | `PreToolUse` hook (`Bash`, `Grep`, `Glob`): `deny` | `PreToolUse` hook, trusted: `deny` |
| — | `PreToolUse` hook (`Bash`) `no-coauthor.sh`: `deny` | the same file, trusted: `deny` |
| — | `permissions.deny`: `Read(~/.ssh/id_*)` | — |
| `megai-keep-going` core | — (Pi applies it to GPT only) | refreshed `~/.codex/hooks/keep-going-core.mjs` |
| `megai-notify` extension | `UserPromptSubmit`, `Stop`, `Notification` hooks | `UserPromptSubmit` hook, trusted, and `notify = [...]` |
| — | `env`: `BASH_DEFAULT_TIMEOUT_MS=600000`, `BASH_MAX_TIMEOUT_MS=7200000` | — |
| retired MCP servers (`agentmemory`, `orbit`, `openbot_context7`) | removed | removed |

Details:

- The generated instruction files start with a short preface that maps Pi-only
  mechanics (`codemode`, Pi extensions, `!!`, `tgrep`) for the other agent. The
  `megai:task-resources` block stays intact, so `scripts/install_task_resources.py`
  keeps working on all three files. Do not edit the generated files; edits are
  overwritten.
- Skills are live symlinks, not copies. An existing real skill directory is
  replaced only when it is identical to Pi's or an older subset of it; a divergent
  copy is kept and reported. Links to skills Pi no longer enables are removed;
  other links are left alone.
- Codex 0.171 no longer reads `~/.codex/prompts`, so Pi prompts become skills whose
  description says they run only when the user invokes `/name`.
- Every Claude home is synced: `~/.claude` and each `~/.claude-<N>` that has its own
  `settings.json` (T3 Code runs extra accounts with `CLAUDE_CONFIG_DIR`). Those homes
  link `CLAUDE.md`, skills and commands to `~/.claude` but keep their own settings and
  MCP list, so before this they ran without the guards and with stale servers.
- Existing MCP servers are never changed, except the retired ones, which are removed.
  Servers with a `url` (streamable HTTP) are synced like stdio ones. Pi's MCP servers
  are removed from Claude's `deniedMcpServers`; other denials are kept. Claude defers
  MCP tools, like Pi's `exposure: deferred`.
- Claude's Bash tool stops a foreground command at 10 minutes unless
  `BASH_MAX_TIMEOUT_MS` says otherwise, whatever timeout the model asks for. In three
  days that sent 45 commands to the background, where the model polled them with
  `sleep` loops. The sync sets the ceiling to the 2 h heavy-job budget and the default
  to 10 minutes; a value the user already set is kept.
- `megai-notify` tells the user when a turn of 3 minutes or more ends or the agent
  needs an answer (desktop notification; Telegram when
  `~/.config/megai/notify.env` holds `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`).
  Its hooks are added only when the command is installed, an existing Codex `notify`
  program is kept, and `MEGAI_NOTIFY=0` turns it off. `megai-notify test` shows where a
  message went. Messages carry the agent, the project folder name and the duration only.
- A `rex __internal` hook is dropped only when `rex` is not installed (it failed on
  every session start). The retired `ecc` marketplace is removed from settings and,
  with `claude plugin marketplace remove`, from the plugin registry.
- A settings file reached through a symlink is updated in place; the link stays.
- A failed `claude` call is reported by action, server name and exit code only: its
  arguments hold the server spec, which can carry a credential.
- The hook adapter imports `~/.pi/agent/extensions/megai-test-guard/guard.mjs`
  live. It blocks a `git push` to dev whose range weakens tests (unless a commit
  carries `Test-Change:`) or exceeds `MEGAI_DIFF_LIMIT`. Errors fail open.
- The action-boundary adapter imports
  `~/.pi/agent/extensions/megai-action-boundary/boundary.mjs` live, so the three agents
  share one rule set (deny wins, then ask, then allow; standing-approved dev delivery
  passes silently). A reserved call (force/main/tag push, PR merge, publish, production
  deploy, `git reset --hard`, risky `rm -rf`, remote data deletion, secret upload, `sudo`, Brokan deletion) gets `ask` in Claude, which also
  holds in `bypassPermissions` mode (headless `claude -p` reports it as a permission
  denial). Codex rejects `ask`, so it gets `deny` with a reason. Broad `pkill`/`killall`
  is denied in both. If the boundary module cannot load, Claude asks and Codex denies;
  routine calls never get output.
- The tgrep guard imports `~/.pi/agent/extensions/tgrep/search-policy.mjs` live
  (`guardTgrepFirst`): Claude's native Grep/Glob tools, `grep -r` (any path) and plain `rg`
  are denied with the tgrep command to use. Allowed: tgrep itself, `... | rg x` and other
  pipe filters, `tgrep ... || rg ...` fallbacks, `rg -uuu`/`--hidden`/`--no-ignore` for
  exhaustive coverage, `rg --version`, and any `rg` when no tgrep is on PATH. A missing
  or broken policy passes silently: search is not a safety boundary.
- `no-coauthor.sh` denies a `git commit|merge|tag|notes` or `gh pr|issue|api|release` command whose
  text carries AI attribution (Claude's `command`, Codex's `cmd` or `script`, string or argv). It needs `jq`, reads only the command line (not a `-F` file), and is
  registered only where the file is installed. The extra Claude homes link `hooks` to `~/.claude`.
- `megai-ci pre-push` runs for pushes made by Pi or Claude Code (their environment variables select
  it; a plain terminal or Codex push is not gated). For dev/main/master it keeps `CHECKS.md` lines and
  asks for 100% coverage of changed CLI lines, recorded with `megai-ci run BASE -- COMMAND`.
- Claude's `permissions.deny` gains `Read(~/.ssh/id_*)`; existing rules are kept.
- Codex runs a hook only after its hash is trusted (`[hooks.state."<key>"]
  trusted_hash` in `config.toml`). The sync reads the current hashes from
  `codex app-server` (`hooks/list`) and trusts only the MEGAI hooks it manages.

Model, provider and thinking settings are never changed. Pi-only extensions
(Factory, lean-prompt, budget-guard, tgrep, codemode) have no counterpart and are
not synced. A missing `claude` or `codex` CLI skips only the steps that need it.

## Receipts and rollback

Before any write, the previous files are copied to
`~/.pi/agent/local-change-receipts/agent-sync-<timestamp>/` (`before/` for files,
`moved/` for replaced skill directories, `manifest.json` with hashes). Restore by
copying them back; `--check` never writes a receipt.

## Tests

```bash
PYTHONDONTWRITEBYTECODE=1 python3 tests/agent_sync.py
PYTHONDONTWRITEBYTECODE=1 python3 tests/megai_ci.py
```

The tests use a temporary `HOME` with fake `claude` and `codex` CLIs and a local
bare Git remote; the real home, Claude and Codex are never touched.
