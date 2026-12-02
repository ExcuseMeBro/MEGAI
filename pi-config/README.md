# 🥧 Pi config: latest snapshot

> The live Pi setup, ready to restore on a new Mac with one command.
> **Pi 1.7.0** and **Pi-Bolt 1.4.0** share `~/.pi/agent`, so both get the same config.

| | |
|---|---|
| 🧠 Default model | `opencode-go/deepseek-v4.1-flash` (`high` thinking) |
| 💭 Thinking | `xhigh` for gpt-6.1-sol, `high` for other models (`modelThinkingLevels`) |
| 🎨 UI work | `APPEND_SYSTEM.md` routes to one design skill, then `ai-design-check`; `ui-taste` gives measured references from real product screens |
| 🤖 Codex CLI | `codex/` → `~/.codex`: gpt-6.1-sol `xhigh`, no approvals, full-access sandbox, same quality and design rules |
| 🐍 Main tool | `ipython`, Unharnessed's persistent Python REPL |
| 🛡️ Safety | every ipython cell passes through `megai-action-boundary`; `megai-test-guard` blocks weakening dev pushes |
| ✅ Verification | "done" is a claim: pass/fail criteria first, a root `CHECKS.md` per project (one line per mistake caught once), an independent read-only checker that reads `CHECKS.md` and defaults to no, proof on every pass, 3 rounds max. Same rules in Pi, Codex and Claude Code |
| 🏭 Factory | `/factory` runs Brokan todo/doing; `factory.json` gates every candidate through an independent read-only reviewer (`opencode-go/deepseek-v4.1-flash:high`) before dev |
| 🧠 Memory | **Engram** is the only durable memory (`mem_search` / `mem_save`); agentmemory is retired |
| 📡 Session history | **Beacon**, local only: Pi, Claude Code and Codex sessions in one trace log, read through the `beacon` MCP |
| 🆓 Free models | `coarena` provider: DeepSeek V4.1 Flash, Ergo 1.0, Gemini 3.8 Flash, GPT-6 Luna |
| 🧩 Contents | 12 extensions · 86 skills · 3 prompts · 5 MCP servers · 2 custom providers · 1 local package |
| 🌱 History | one commit per snapshot on `pi` |

## 🆕 What changed (snapshot 2026-12-03, verification)

Based on "Verification Engineering" (agents grade themselves kindly, so the maker never grades its own work).

| | Change |
|---|---|
| ✅ | **`AGENTS.md` → Verification section**: acceptance as pass/fail lines before edits; plan checked first on large tasks; ground truth (run, open, click, recompute) instead of re-reading; a RED test reproduces the reported symptom |
| 📋 | **`CHECKS.md`** at each repo root: every mistake the user, a reviewer or a Factory lesson catches becomes one line `- <check> (source: <task>)`, under 40 lines, never edited to make work pass. Removing, rewriting or merging lines needs the user's OK and a `Checks-Change: <reason>` commit trailer |
| 🔍 | **`megai-change-review` reads `CHECKS.md`**: approved base version first, changes after it; the reviewer must answer every check with `PASS/FAIL/N/A <check> — <evidence>`, or the report is malformed (exit 2, as is a cut or unreadable `CHECKS.md`). With `--fail-on`, a FAIL or a check removed without `Checks-Change:` exits 3, so Factory blocks the candidate. Repos without `CHECKS.md` work as before |
| 🧑‍⚖️ | Independent checker is now required for every code change except docs-only or single-line ones (it was Factory-only); fix and re-review at most **3 rounds**, then a Brokan blocker |
| 🧾 | **Proof on every pass**: review notes and reports list `PASS <criterion> — <evidence>` (command/worker job, full SHA, screenshot or log) |
| 🤝 | Codex and Claude Code get the same text through `megai-agent-sync` (`~/.codex/AGENTS.md`, `~/.claude/CLAUDE.md`); the skill is symlinked into both |
| 📁 | **`rules/` is now in the snapshot**: `AGENTS.md` loads these files by trigger, but `export.sh` did not copy them; `install.sh` restores and backs them up. The skills `rules/ui-design.md` names now ship too: `fix-layout-shift` (new) and `break-ui` (updated), both enabled |
| 🔢 | Checks are numbered `C1…Cn` in the packet and each must be answered exactly once with evidence; removals are judged against the merge base, so a check another task added later never blocks you; `Checks-Change:` needs a real reason (4+ chars) and drops the approved lines from the checks to answer. A `CHECKS.md` without `- ` lines asks nothing; an unreadable merge-base copy exits 2 |
| 🧰 | `install.sh` step `skillruntime`: `npm ci` + Playwright ffmpeg for `fix-layout-shift`, which runs its script in place; warns when Chrome or a system `ffmpeg` (for `compare`) is missing |
| 🧪 | Checked with the reviewer itself over 3 rounds: rounds 1 (7 findings), 2 (merge-base removals, trailer approval, per-check answers, skill runtime) and 3 (empty `CHECKS.md`, unreadable merge base, approved-removal FAIL, ffmpeg warning; no critical/high) were fixed before push. Upstream `fix-layout-shift` notes (unknown `network` profile not rejected, `auth.json` mode, selector text in `report.md`, Phase 2 still says to copy the script) are left to upstream |
| ⏸️ | Kept out on purpose: live `models.json` provider removal and `enabledModels`, still in progress on the source Mac |

## Earlier: snapshot 2026-12-03, ui-taste

| | Change |
|---|---|
| 🎨 | **New skill `ui-taste`** ([rob1-alt/ui-taste](https://github.com/rob1-alt/ui-taste) at `edbf0b6`, MIT): real screens from well-designed products with the fonts, type scale, colours and radii measured on the live page, a reference search (`find_refs.py`) and an anti-slop review of the rendered page |
| 🧭 | **UI routing reads `ui-taste`** next to `anti-ui-slop` (`AGENTS.md`), and `rules/ui-design.md` says when and how: 1-3 references per concrete decision, evidence not a template, the project's own system wins; `shot.py` renders the local dev server headless, `capture.py`/`find_art.py` reach third-party sites only on request |
| 📦 | The ~460 MB screenshot library stays out of git: `export.sh` skips `skills/ui-taste/library/screens`, and `install.sh` (step `uitaste`) fetches it at the commit pinned in `skills/ui-taste/.source`, keeps it across re-runs, and installs pillow, playwright and Chromium for the scripts |
| 🤖 | Codex CLI: `[features] code_mode = true` |

## Earlier: snapshot 2026-12-03

| | Change |
|---|---|
| 🧠 | **agentmemory → Engram**: the `engram` MCP replaces agentmemory in Pi and Codex; agentmemory's Pi package and Codex hooks are gone |
| 📡 | **Beacon added beside Engram**: `beacon.ts` Pi extension, Codex hooks and OTLP to `127.0.0.1:4317`, `beacon` MCP (deferred). Engram keeps facts; Beacon keeps raw session history |
| 🔒 | Beacon stays local: no Beacon Cloud, `share` or evaluations; `BEACON_TELEMETRY=0` and `BEACON_INTEL=0` |
| 🆓 | New providers in `models.json`: `coarena` (4 free models) and `oneaiapikey` |
| 🛡️ | New MCP: `securitycontext` (open-source security data) |
| 🏭 | Factory reviewer is now `deepseek-v4.1-flash:high`; new `regression.mjs` (a returned task needs a regression test) |
| 🌙 | New skill `dream` (memory cleanup, dry run first); Expo/EAS skills turned off |
| 📚 | Packages: pi-web-access 0.48.0 · billion-context 0.1.217 · skill-diet 0.2.0 · **pi-autoresearch 2.0.0** |
| 🎯 | New extension `opencode-single-model`; Pi retries up to 8 times |
| ⚡ | Pi-Bolt 1.3.1 → 1.4.0 |

---

## 🚀 New Mac: one command

```sh
curl -fsSL https://raw.githubusercontent.com/ExcuseMeBro/MEGAI/pi/install.sh | bash
```

✅ **Needs:** macOS on Apple silicon and the Xcode Command Line Tools (`xcode-select --install`).
🙅 **Does not need:** sudo or Homebrew. Everything installs per user.

### 📦 What the script does

| | Step | Details |
|---|---|---|
| 🟢 | **Node 22** | From nodejs.org, checksum verified, into `~/.local/share/pi-node`. Skipped when a recent Node exists. |
| 🥧 | **Pi** | Official `pi.dev` installer. It always installs the latest version; the script warns if that differs from `versions.env`. |
| ⚡ | **Pi-Bolt** | Official `pi-bolt.opensec.in` installer, pinned to `PIBOLT_VERSION`. |
| ⚙️ | **Config** | `agent/` into `~/.pi/agent`, and `extras/config` into `~/.config`. |
| 📚 | **Pi packages** | `npm ci` from the lockfile: exact versions, with the same peer handling Pi uses. |
| 🔌 | **MCP servers** | agentmemory and figma-console from their lockfiles. brokan builds with `cargo install --locked` at a pinned revision; rustup is installed if needed. |
| 🐍 | **ipython kernel** | uv + Python 3.12, pinned `requirements.txt`, and `unharnessed-runtime` at a pinned Unharnessed commit. |
| 🧹 | **megai-task-resources** | Installed from MEGAI `dev`. |
| 🛣️ | **PATH** | Adds `~/.local/bin` to `~/.zprofile` if it is missing. |

🔁 **Safe to run again.**
- Existing config is backed up to `~/.pi/agent/backups/pre-restore-*`.
- Credentials, sessions and trust decisions are never touched.

⏭️ **Skip steps** by naming them in `PI_RESTORE_SKIP`, for example:

```sh
PI_RESTORE_SKIP=brokan,megai bash install.sh
```

Step names: `pi` · `pibolt` · `config` · `codex` · `packages` · `mcp` · `brokan` · `kernel` · `uitaste` · `skillruntime` · `megai`.

### 🔑 Afterwards: logins (you do these)

The script prints this list at the end:

1. 🤖 Run `pi-bolt`, then `/login`, then choose **OpenAI** and sign in with ChatGPT.
2. 🌌 Sign in to the Antigravity accounts again from inside Pi.
3. 🎨 Figma MCP: `echo 'export FIGMA_ACCESS_TOKEN=figd_...' >> ~/.zshrc`
4. 🔐 OAuth MCP servers: `/mcp` inside Pi.
5. 📋 brokan: run `brokan service install`, and turn on board Sync in its Settings.
6. 🧠 **Engram** (the script does not install it yet): put the `engram` binary at `~/.local/bin/engram`. Memories live in `~/.engram/engram.db` on the old Mac and are not copied.
7. 📡 **Beacon** (the script does not install it yet), local only:
   ```sh
   brew trust asymptote-labs/tap && brew tap asymptote-labs/tap && brew install beacon
   BEACON_TELEMETRY=0 BEACON_MANAGED_INGEST=0 beacon endpoint install --harness claude,codex,pi < /dev/null
   ```
   Until then Pi's `beacon` extension and MCP server have nothing to talk to, and Codex's two Beacon hooks fail without blocking.
8. 🆓 Coarena: add its key to `auth.json` under `coarena`.
9. 🤖 Codex CLI: `codex login`. Its config runs with no approvals and no sandbox, so use it in git repos.

---

## 🗂️ What is inside

```
agent/                 → ~/.pi/agent
├── settings.json      model, tools, packages, skill & prompt allowlists
├── AGENTS.md          global agent instructions
├── APPEND_SYSTEM.md   system prompt addendum
├── factory.json       Factory review gate: reviewer model, fail level, repair rounds
├── defaults/          ORCHESTRATOR.md, AGENTS.md, verify.mjs
├── extensions/        🛡️ megai-action-boundary · 🔁 megai-keep-going · ✂️ megai-lean-prompt
│                      📏 megai-project-size · 🔎 tgrep · 🐍 ipython · 🏭 megai-factory
│                      🌊 megai-factory-flow · 🧪 megai-test-guard · 💰 megai-budget-guard
│                      📡 beacon · 🎯 opencode-single-model
├── local-packages/    pi-agy-acp 0.2.0 (Antigravity ACP, MIT)
├── prompts/           mdev · prdev · rwbrowser
├── rules/             trigger-loaded parts of AGENTS.md (worker, coworktree, ui-design, …)
├── skills/            85 skills (new: 🌙 dream)
├── models.json        🆓 coarena · oneaiapikey providers (keys stay in auth.json)
├── mcp.json           📋 brokan · 🧠 engram · 🎨 figma-console · 🛡️ securitycontext · 📡 beacon
├── npm/               package.json + package-lock.json
└── uh-kernel/         requirements.txt + SOURCE (kernel recipe)
extras/
├── agentmemory-package/   lockfile for the retired agentmemory MCP (export.sh still copies it)
├── figma-console-mcp/     lockfile for the Figma MCP
└── config/billion-context/billion-context.json   subagents off, no auto-update
codex/                 → ~/.codex: config.toml (tokens as ${VAR}), AGENTS.md, keep-going Stop hook
                         (Claude Code's ~/.claude/CLAUDE.md is generated from agent/ by `megai-agent-sync`, MEGAI dev)
versions.env           pinned versions and revisions
install.sh             🚀 restore
export.sh              📸 snapshot
```

### 🐍 About the ipython default

`settings.json` sets `"defaultTools": ["read", "codemode"]`:

- ❌ The built-in `bash`, `edit` and `write` tools are off.
- 🐍 The `ipython` extension tool does that work: files, shell through `bash()`, and data.
- 📖 `read` stays, so Pi keeps listing skills.
- 🧩 Extension tools stay on: tgrep, web, memory and image.

Why: on 34 Aider polyglot Python exercises, ipython solved 28/34 against 27/34, with **34% fewer tokens** and 20% fewer turns.

### 🔒 What is *not* here, on purpose

| | Excluded |
|---|---|
| 🔑 | `auth.json`, `antigravity-accounts.json`, `mcp-auth.json` (credentials) |
| 💬 | `sessions/` (conversations), `trust.json` |
| 🗃️ | `models-store.json`, `backups/`, `install/`, `bin/`, caches |
| 🧠 | `~/.engram` and `~/.beacon` data, `~/.agentmemory` data, `~/.pi/helpers` (project scripts), the old `~/.config/pi-agy-lean` profile |

In `mcp.json`:
- Secret env values are stored as `${VAR}` placeholders.
- `__HOME__` and `__NODE__` are filled in at install time.
- `deviceId` is removed from `settings.json`.

---

## 📸 Updating the snapshot (on the source Mac)

```sh
./export.sh    # regenerates agent/, extras/ and versions.env from the live setup
```

ui-taste's screenshot library is not exported; when you update ui-taste, put the new upstream commit in `~/.pi/agent/skills/ui-taste/.source` so `install.sh` fetches the matching screens.

🚨 `export.sh` **refuses to finish** if any credential value from the live auth files ends up in the snapshot. Once it passes, commit and push one snapshot commit (never force-push).

---

## ✅ How it was verified

The script was run into an **empty `$HOME`** with a minimal PATH and Homebrew hidden, as on a brand-new Mac:

- 🥧 Pi 1.5.2 and ⚡ Pi-Bolt 1.2.1 installed and ran.
- 📄 Config files are **byte-identical** to the source. The only exceptions are the node path and the Figma token placeholder.
- 📚 The Pi package and Figma npm trees are identical. agentmemory gets 3 extra optional wasm fallback packages, which are harmless.
- 🐍 The kernel's packages are identical.
- 🧪 Pi-Bolt ran a real `ipython` cell, and its tool list matched the source Mac.
- ⚠️ The brokan Rust build was **not** run in the test because host memory was low. Its pinned revision and `Cargo.lock` were confirmed on GitHub.
