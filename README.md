# 🚀 MEGAI

One working setup for three coding agents: **Pi**, **Claude Code** and **Codex**. Rules, skills, MCP
servers and safety guards are written once for Pi and generated for the other two. The commands that
deliver code, share the machine and track work live here too.

| Start here | |
| --- | --- |
| 🥧 [pi-config](pi-config/README.md) | the live setup and its one-command restore |
| 🔄 [Agent sync](docs/agent-sync.md) | how Claude Code and Codex get the same setup |
| 🧱 [Task resources](docs/task-resources.md) | heavy-job slots, containers, disk and memory |
| 👥 [Team](docs/team.md) | the read-only planner over the Brokan board |
| 🧭 [Captain](docs/megai-captain.md) | several cards in one run |

## ⚡ Quick start

### The full setup (recommended)

```bash
curl -fsSL https://raw.githubusercontent.com/ExcuseMeBro/MEGAI/main/pi-config/install.sh | bash
```

It needs macOS on Apple silicon and the Xcode Command Line Tools, and no sudo. Existing config is backed
up first; credentials and sessions are not touched. Steps, skips and logins:
[pi-config/README.md](pi-config/README.md#-new-mac-one-command).

Already have the setup and changed a rule, skill or MCP server in `~/.pi/agent`?

```bash
megai-agent-sync --check    # what would change; writes nothing
megai-agent-sync            # apply it to Claude Code and Codex
```

### The clean Pi profile

A smaller profile with only Pi and a few pinned packages, from [pi-defaults](pi-defaults). It requires
Python 3.11+, Node 22.22+, Git, npm, uv and jq, and uses the standard home directories (custom
`MEGAI_HOME` / `PI_CODING_AGENT_DIR` values are rejected).

> ⚠️ **It makes no backups.** `--reset` deletes Pi credentials, sessions and old settings.

```bash
python3 pi-defaults/install.py                        # new install, or update of this same profile
python3 pi-defaults/install.py --reset --remove-omp   # destructive reset
```

Without `--reset` it stops if `~/.pi/agent` already holds a configuration it did not install.

The root `install.sh` does the same from `main`; there the reset needs an explicit
`MEGAI_PI_RESET=1 MEGAI_REMOVE_OMP=1`. After a reset, open `pi` and use `/login`. Pi startup never updates
packages or builds indexes by itself.

## 🔄 One source, three agents

```
~/.pi/agent  (AGENTS.md, rules, skills, prompts, mcp.json, guards)
     │  megai-agent-sync
     ├──► ~/.claude, ~/.claude-<N>   CLAUDE.md, skills, commands, MCP servers, hooks
     └──► ~/.codex                   AGENTS.md, skills, config.toml, hooks
```

`megai-agent-sync` mirrors the working Pi profile and changes only what it manages. Hooks in Claude Code
and Codex import the same guard code Pi runs, so a guard fix reaches all three at once. To change a shared
rule, edit it in `~/.pi/agent`, sync, then run `bash pi-config/export.sh` and deliver the snapshot.

## 🛡️ Safety

Agents here work without a permission prompt for each command, so guards hold the few actions that need a person.

| Guard | Covers | Where |
| --- | --- | --- |
| [`megai-action-boundary`](pi-config/agent/extensions/megai-action-boundary/README.md) | asks before main pushes and merges, releases, publishing, deploys, infrastructure or data destruction, and destructive file or Git cleanup. A push or plain merge the user just asked for runs without a second prompt | Pi, Claude Code and OpenCode ask; Codex refuses |
| [`megai-test-guard`](pi-config/agent/extensions/megai-test-guard/README.md) | dev pushes that delete or weaken tests | Pi, Claude Code, Codex, OpenCode |
| `megai-ci` | a global Git `pre-push` hook (Git 2.54+). A push to `dev`, `main` or `master` may not drop `CHECKS.md` lines without a stated reason, and changed CLI code needs a recorded run with 100% coverage of its changed lines | pushes made by Pi or Claude Code, in every repository; not your own terminal, not Codex |
| `no-coauthor.sh` | AI attribution in commit and PR text | Claude Code, Codex |

They catch known command patterns and are not a sandbox. Agents on the Mac have full access, so an
agent that reads untrusted content, such as outside PRs or web pages, belongs in a restricted container.

## 🧱 Four layers: where each part lives

An agent system has four layers: a loop, a graph of steps, a harness of
capabilities, and a meta-harness that runs many agents under one policy.

| Layer | What it does | In MEGAI |
| --- | --- | --- |
| 🔁 Loop | Observe → reason → act → check, until the goal is met | Pi, Claude Code and Codex agent loops; [`megai-keep-going`](pi-config/agent/extensions/megai-keep-going) stops premature endings; "done" is a claim and only a run check is proof ([`AGENTS.md`](pi-config/agent/AGENTS.md), Verification) |
| 🕸️ Graph | Steps with conditions, pass/retry branches and shared state | [`megai task start/verify/ready/deliver`](docs/task-runner.md) and [Captain](docs/megai-captain.md); Brokan is the shared state |
| 🔌 Harness | Tools, permissions, context, memory and traces for one agent | [Skills](pi-config/agent/skills), MCP servers, Pi-Bolt's default tools and `tgrep` search; the guards above set the limits; Engram holds memory |
| 🎛️ Meta-harness | Many agents under one policy, with shared resources and monitoring | [`megai-agent-sync`](docs/agent-sync.md) gives all agents the same rules; `fleet` and [task resources](docs/task-resources.md) share the machines; [Team](docs/team.md) reads the board; `CHECKS.md` gates every change and [`megai-change-review`](pi-config/agent/skills/megai-change-review) the risky ones |

## 🧰 Commands

Installed into `~/.local/bin` by the full setup:

| Command | What it does |
| --- | --- |
| `megai-agent-sync` | copies the Pi setup into Claude Code and Codex |
| `megai-deliver task/<slug>` | rebased task branch → `dev`, push, remote check, cleanup |
| `megai-ci run <base> -- <check>` | runs the check on the committed tree and records the CLI coverage the push gate asks for |
| `megai-task-resources slot -- <cmd>` | runs a heavy job when memory allows; also `capacity`, `mem`, `disk`, `labels`, `cleanup`, `sweep` |
| `fleet`, `worker` | choose the Mac or the Linux worker, and run jobs there |
| `megai-context` | bounded source excerpts for a handoff |
| `megai-task-metrics` | where agent wall time went |
| `megai-notify` | notification when a long turn ends or a question waits |

`bin/megai` belongs to the clean profile: `megai doctor`, `megai task …`, `megai report`, `megai budget`,
`megai queue`. Run `megai help` for the list.

### Heavy jobs

One switch decides where test suites and builds run: `fleet mac`, `fleet mac+worker` or `fleet auto`. On
the Mac every heavy job takes a slot. The number of slots follows memory in use by programs; file cache
does not count, because macOS frees it on demand. See [task resources](docs/task-resources.md).

### Explicit task automation

`megai task start|verify|ready|deliver` provides native isolated worktrees,
source-pinned check receipts and guarded, queue-serialized dev delivery. No daemon,
automatic rebase, main push or Plane status changes. See [task flow](docs/task-runner.md)
for caller attestations, installation boundaries and blocked-delivery recovery.

### Coordinator rollout pilot (opt-in)

[Local Coordinator rollouts](docs/coordinator-rollout.md) exercise canary, bounded parallel waves and
rollback with synthetic bundles, without touching installed Pi or live hosts.

<a id="brokan-and-branches"></a>

## 🗂️ Tasks, branches and delivery

Brokan tracks the work: todo → doing → review → done. An agent moves a card to `review` after a verified
delivery; only the user sets `done`.

1. Branch `task/<slug>` from the newest remote `dev`, in its own Git worktree.
2. Make the change, run the focused checks, commit.
3. Rebase, run the required checks once on the final commit, and deliver with `megai-deliver`: fast-forward
   only, then a fresh fetch confirms the commit is on remote `dev`.
4. `main` changes only through a `dev` → `main` pull request the user asked for.

The persistent branches are `dev` and `main`. The old `pi` branch is a frozen archive of config snapshots.
A monorepo gets one worktree per task; a folder of separate repositories gets one per affected repository.
Active, dirty or unmerged worktrees are kept.

`/mdev` merges finished task branches into `dev` and cleans up. `/prdev` opens or reuses the
`dev` → `main` pull request without merging it. Neither promotes `main`.

The retired `/factory` prompt, its delegation tool and the former Plane `factory-plan`/`factory-start`
helpers are not installed. Do not delete existing task receipts or foreign worktrees because of that.

<a id="token-economy"></a>

## 🪙 Token economy

### Oppi benchmark: Bash output on Mac and Linux worker

[MEGAI Oppi](pi-config/agent/extensions/megai-oppi/README.md) shows the start and
end of a long Bash log and keeps Pi's link to the full output. With **55,648 bytes**
of test output, the model used **36.9% fewer tokens** and the task took **19.1%
less time** on average. The short summary saved no tokens.

| Test output | Tokens off → on | Wall time off → on |
| --- | ---: | ---: |
| Full log (55,648 bytes) | 26,604 → 16,777 | 8.90 s → 7.20 s |
| Summary (111 bytes) | 13,703 → 13,703 | 6.15 s → 6.82 s |

Pi 1.10.0 · `openai-codex/gpt-6.3-astra` · four matched pairs per size.
These are mean totals per task, including cached tokens, not billing estimates.
The model reported the final test counts, not a diagnosis of a failure in the
middle of the log. [Method and per-host results](pi-config/agent/extensions/megai-oppi/README.md#benchmark)
· [All 20 runs](benchmark/oppi/records.csv)

### Everyday usage

Most tokens of a long session are earlier context read again, so context size matters more than any single answer.

- **Look yourself with `!!`.** In Pi, `!command` sends its output to the model; `!!command` does not.
- **Keep `AGENTS.md` small.** It is sent with every request. Procedures belong in skills and rule files,
  which load only when their trigger applies.
- **Enable tools by task.** `pi --tools read,grep,find,ls` is a strict allowlist, `--exclude-tools` filters
  the list, `--no-builtin-tools` keeps extension tools only.
- **New task, new session.** `/compact` at phase boundaries, not per message; a summary can lose detail.

`megai report --text` shows turns, prompt tokens per turn and reported cost from local sessions, and
`megai budget --check` previews the optional context budget. These are provider-reported numbers, not
bills. `benchmark/handoff-cost/measure.py` measures how much one agent repeats of another's reading.
Model choice stays with the user; the opt-in `native` and `economy` presets (GPT Sol or DeepSeek Flash) only
set startup preferences.

<a id="local-project-configuration"></a>

## ⚙️ Local project configuration

Copy [the template](pi-defaults/projects/template.json) to `.pi/project.json` in a
project, and keep repository rules in its `AGENTS.md`. For grouped repositories use `layout: "multi"` and
component-relative paths in `repositories`. The installers do not edit project files or create or delete
project branches.

## 📁 Repository map

| Path | Contents |
| --- | --- |
| [pi-config/](pi-config/README.md) | snapshot of the live setup, its installer and exporter |
| [scripts/](scripts) | sources of the `megai-*` commands and their installers |
| [pi-defaults/](pi-defaults) | the clean Pi profile |
| [bin/](bin), [lib/](lib) | the `megai` command |
| [docs/](docs) | guides; `docs/history/specifications/` holds old specifications as records |
| [tests/](tests) | tests for everything above |
| [benchmark/](benchmark) | measurements and their raw records |
| [skills/](skills), [pi-skill/](pi-skill), [task-flow/](task-flow), [t3/](t3) | skills and workflows for particular hosts |
| `omp-*` | profiles for the retired OMP agent |

<a id="verification-and-operation"></a>

## ✅ Checks

[CHECKS.md](CHECKS.md) is the list of standing checks; run the lines that cover what you changed. The usual set:

```bash
node --test tests/pi-action-boundary.test.mjs tests/pi-test-guard.test.mjs tests/opencode-guard.test.mjs
/usr/bin/python3 -B tests/agent_sync.py
/usr/bin/python3 -B tests/megai_ci.py
/usr/bin/python3 -B tests/task_resources.py
python3 -B -m unittest tests.megai_deliver tests.megai_notify tests.megai_task_metrics
pi-config/extras/bin/fleet.test.sh </dev/null
```

For the clean profile: `python3 -B tests/pi_defaults.py`, `python3 -B tests/pi_delivery.py`,
`node pi-defaults/verify.mjs` (installed Pi, no model request) and `megai doctor`.

### Tools in the clean profile

| Default | Purpose |
| --- | --- |
| 🤖 Pi | native agent, user-selected provider and model |
| [Ruff](https://docs.astral.sh/ruff/) | Non-mutating Python checks on changed files |
| 🔎 tgrep, codedb | ranked text search and code structure |
| 🌐 [pi-web-access](https://github.com/nicobailon/pi-web-access), 🔌 [MCP adapter](https://github.com/nicobailon/pi-mcp-adapter) | public search and lazy MCP servers |

Pinned versions and integrity hashes are in [package-lock.json](pi-defaults/package-lock.json). Extensions
run with normal Pi process access. Public web searches must not contain private repository content or credentials.
