# 🥧 Pi config: the live setup

> The Pi, Claude Code and Codex setup in daily use, ready to restore on a new Mac with one command.
> **Pi 1.12.0** and **Pi-Bolt 1.6.0** share `~/.pi/agent`, so both get the same config.
> Exact versions: [versions.env](versions.env).

| | |
|---|---|
| 🧠 Default model | `openai-codex/gpt-6.3-astra`, `high` thinking. `enabledModels` also holds `openai-codex/gpt-6.2-sol`, `openai-codex/gpt-6.1-terra` and `opencode-go/deepseek-v4.1-flash` |
| 🤖 Codex CLI | `codex/` → `~/.codex`: `gpt-6.1-terra` at `low`, compact at 217k, no approvals, full-access sandbox |
| 🟠 Claude Code | rules, skills, prompts, MCP servers and hooks generated from `agent/` by [`megai-agent-sync`](../docs/agent-sync.md) |
| 📜 Rules | [AGENTS.md](agent/AGENTS.md) + [APPEND_SYSTEM.md](agent/APPEND_SYSTEM.md), about 9 KB on every request; 13 [rule files](agent/rules) load only when their trigger applies |
| 🛡️ Safety | [`megai-test-guard`](agent/extensions/megai-test-guard/README.md) blocks weakening dev pushes; `megai-ci` checks agent pushes to dev and main |
| 🧪 Heavy jobs | `fleet` picks this Mac or the Linux worker; Mac jobs take a [memory-checked slot](../docs/task-resources.md) |
| 🧠 Memory | **Engram** is the only durable memory (`mem_search` / `mem_save`) |
| 🎨 UI work | one required read, `designer-me`; `ui-taste` (references) and `break-ui` (worst-case data) load on demand |
| 🧩 Contents | 8 extensions · 18 enabled skills · 5 bundled prompts (4 enabled) · 6 MCP servers · 1 local package |

Older change notes are in [HISTORY.md](HISTORY.md); newer ones are in the Git log.

## 🚀 New Mac: one command

```sh
curl -fsSL https://raw.githubusercontent.com/ExcuseMeBro/MEGAI/main/pi-config/install.sh | bash
```

✅ **Needs:** macOS on Apple silicon and the Xcode Command Line Tools (`xcode-select --install`).
🙅 **Does not need:** sudo or Homebrew. Everything installs per user.

From a checkout, run `bash pi-config/install.sh`. `PI_RESTORE_BRANCH` picks another branch for the piped form.

### 📦 What the script does

| Step name | What it installs |
|---|---|
| *(always)* | Node 22 from nodejs.org, checksum verified, into `~/.local/share/pi-node`; skipped when a recent Node exists. Adds `~/.local/bin` to `~/.zprofile` if missing |
| `pi` | Pi from the official `pi.dev` installer. It installs the latest version and warns if that differs from `versions.env` |
| `pibolt` | Pi-Bolt from its official installer, pinned to `PIBOLT_VERSION` |
| `config` | `agent/` into `~/.pi/agent`, `extras/config` into `~/.config`, and `fleet` + `worker` as a verified pair |
| `codex` | `codex/` into `~/.codex` |
| `packages` | Pi packages with `npm ci` from the lockfile |
| `mcp` | figma-console from its lockfile |
| `brokan` | Brokan with `cargo install --locked` at a pinned revision; installs rustup if needed |
| `uitaste` | the ui-taste screenshot library at the commit in `agent/skills/ui-taste/.source` |
| `skillruntime` | runtimes some skills need, and `megai-blast` for change reviews (Go 1.26+, optional) |
| `megai` | `megai-task-resources`, `megai-deliver`, `megai-task-metrics`, `megai-context`, `megai-agent-sync` and `megai-ci` from the same checkout; then syncs Claude Code and Codex and registers the push gate in the global Git config |

Codex goes to `$CODEX_HOME` when that is set. With `codex` skipped, the `megai` step leaves Codex alone too.

Skip steps by name:

```sh
PI_RESTORE_SKIP=brokan,uitaste bash pi-config/install.sh
```

🔁 **Safe to run again.** Existing config is first backed up to `~/.pi/agent/backups/pre-restore-*` and
`~/.codex/backups/pre-restore-*`. Then `defaults`, `extensions`, `prompts`, `rules`, `skills` and
`local-packages` are replaced as whole folders, so local additions there survive only in the backup.
Credentials, sessions and trust decisions are never touched.

### 🔑 Afterwards: logins (you do these)

1. 🤖 `pi-bolt`, then `/login` → **OpenAI**, sign in with ChatGPT. The default model needs it.
3. 🎨 Figma MCP: `echo 'export FIGMA_ACCESS_TOKEN=figd_...' >> ~/.zshrc`
4. 🔐 MCP servers that use OAuth: `/mcp` inside Pi.
5. 📋 Brokan: `brokan service install`, then turn on board Sync in its Settings.
6. 🤖 Codex CLI: `codex login`. Its config has no approvals and no sandbox, so use it in Git repos.
7. 🧠 Engram (not installed by the script): put the `engram` binary at `~/.local/bin/engram`. Memories
   live in `~/.engram/engram.db` on the old Mac and are not copied.
8. 🔌 Optional MCP servers, not installed by the script: `cargo install firecrawl-local` and
   `npm install -g @swmansion/argent`. The same rule holds for every local MCP server: while its program
   is missing its entry is left out of Pi and Codex, and the restore names it; install the program and
   run the restore again.
9. 🔑 Optional, OpenCode Go: add its key to `~/.pi/agent/auth.json` as
   `"opencode-go": {"type": "api_key", "key": "..."}`.

## 🗂️ What is inside

```
agent/                 → ~/.pi/agent
├── AGENTS.md          global agent instructions (the source for Claude Code and Codex too)
├── APPEND_SYSTEM.md   system prompt addendum
├── settings.json      model, packages, skill and prompt allowlists
├── mcp.json           brokan · engram · figma-console · securitycontext · firecrawl · argent
├── models.json        custom providers, keys as ${VAR} or in auth.json
├── defaults/          files of the clean profile that Pi still reads
├── extensions/        see below
├── rules/             parts of AGENTS.md loaded on a trigger
├── skills/            skill folders; settings.json enables 18 (including the optional ego-browser link)
├── prompts/           mdev · prdev · grill · stretch (rwbrowser ships, not enabled)
└── npm/               package.json + package-lock.json
codex/                 → ~/.codex: config.toml, AGENTS.md, hooks
extras/                fleet + worker, figma-console lockfile
versions.env           pinned versions and revisions
install.sh             restore
export.sh              snapshot
CHECKS.md              checks for this folder
```

### Video editing

Until this branch is merged, use a checkout of `video-editing` and run `bash pi-config/install.sh`
there, **not** the main-branch command above.

The restore enables [video-editing](agent/skills/video-editing/SKILL.md) for local footage and
[Cinetic Studio 3.1](agent/skills/cinetic-studio/SKILL.md) for motion graphics. Run this once on the
editing Mac, with uv, Git 2.49+, FFmpeg and ffprobe on PATH:

```sh
bash ~/.pi/agent/skills/video-editing/setup.sh --all
```

This provisions a private Python environment, a checksum-verified multilingual Whisper model and
[eight pinned reference packs](agent/skills/video-editing/sources.json) under
`~/.local/share/megai-video`. Omit `--all` for just Python. No media is uploaded. Remotion dependencies
belong to each film project; Blender is optional. The snapshot excludes the pack cache, footage,
model weights and host-only Captain prompt paths and Aheno hook.

Try `/skill:video-editing Turn my local screen recording into a 30s vertical cut with Uzbek captions`.
Offline checks from the repository root on macOS:
`~/.local/share/megai-video/.venv/bin/python -B tests/video_editing.py`.

### 🧩 Extensions

| Extension | What it does |
|---|---|
| [`megai-test-guard`](agent/extensions/megai-test-guard/README.md) | refuses a dev push that deletes or weakens tests |
| [`megai-budget-guard`](agent/extensions/megai-budget-guard) | records long or expensive turns; it observes and does not stop them |
| [`megai-keep-going`](agent/extensions/megai-keep-going/README.md) | continues a turn that ended before the work was finished |
| [`megai-lean-prompt`](agent/extensions/megai-lean-prompt/README.md) | shortens the system prompt; `prompt-probe.mjs` checks the result |
| [`megai-lean-tools`](agent/extensions/megai-lean-tools/README.md) | shortens tool definitions: 18,010 → 13,992 tokens per request; `MEGAI_LEAN_TOOLS=0` turns it off |
| [`megai-oppi`](agent/extensions/megai-oppi/README.md) | keeps the start and end of a long Bash log and links the full output |
| [`megai-model-router`](agent/extensions/megai-model-router/README.md) | opt-in with `MEGAI_MODEL_ROUTER=1`; off by default |
| `tgrep` | ranked text search tool |

[Oppi benchmark](agent/extensions/megai-oppi/README.md#benchmark): on a 55,648-byte test log, four matched
pairs averaged 36.9% fewer tokens and 19.1% less wall time. A 111-byte summary saved no tokens. The
[MCP prompt check](agent/extensions/megai-lean-prompt/README.md#checks) recognizes both the older server
list and the codemode namespaces of newer Pi versions.

### 🔒 What is *not* here, on purpose

| | Excluded |
|---|---|
| 🔑 | `auth.json`, `antigravity-accounts.json`, `mcp-auth.json` (credentials) |
| 💬 | `sessions/` (conversations), `trust.json` |
| 🗃️ | `models-store.json`, `backups/`, `install/`, `bin/`, caches |
| 🧠 | `~/.engram` data, `~/.pi/helpers` (project scripts) |
| 🖥️ | machine-local Codex tables (projects, hook trust, plugins, desktop), app-owned skill links such as `ego-browser` |

Secret values are stored as `${VAR}` placeholders. `__HOME__` and `__NODE__` are filled in at install time.
`deviceId` is removed from `settings.json`. The installer links `ego-browser` again where the app exists.

## 📸 Updating the snapshot (on the source Mac)

```sh
bash pi-config/export.sh    # regenerates agent/, codex/, extras/ and versions.env from the live setup
```

🚨 It **refuses to finish** if a credential value from the live files, or a literal value under a key such as
`apiKey` or `*_TOKEN`, ends up in the snapshot. The snapshot is built and checked in a private folder first,
so a refused export leaves the working tree as it was. The rules are in
[`export_filter.py`](export_filter.py), tested by `python3 tests/pi_config_export.py`. This
repository is public, so also read the diff for private project names and hosts before you commit. Deliver
the commit through `dev` like any other change.

When you update ui-taste, put the new upstream commit in `~/.pi/agent/skills/ui-taste/.source`; its
screenshots are not exported.

## ✅ Checks

[CHECKS.md](CHECKS.md) and the root [CHECKS.md](../CHECKS.md) list the standing checks. To try the restore
without touching your setup, run it into an empty home:

```sh
HOME=$(mktemp -d) PI_RESTORE_SKIP=pi,pibolt,packages,mcp,brokan,uitaste,skillruntime bash pi-config/install.sh
```

On 2026-12-22 that run finished in 37 s with 1,044 files; the shared rules and MEGAI commands matched the
live Mac. It skips the network steps named above, so those are not covered by it.
