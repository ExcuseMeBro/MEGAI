# 🥧 Pi config: latest snapshot

> The live Pi setup, ready to restore on a new Mac with one command.
> **Pi 1.7.0** and **Pi-Bolt 1.4.0** share `~/.pi/agent`, so both get the same config.

| | |
|---|---|
| 🧠 Default model | `opencode-go/deepseek-v4.1-flash` (`high` thinking) at startup; `enabledModels` also holds `openai-codex/gpt-6.2-sol` and `openai-codex/gpt-6.1-terra` (ChatGPT Pro, restored 2026-12-03) |
| 💭 Thinking | `high` by default (`modelThinkingLevels` still holds the unused `xhigh` entry for gpt-6.1-sol) |
| 🎨 UI work | one required read, **`designer-me`** (~1.9k tokens): our models' design gaps, the project's taste kit in `design/reference/`, and a table that loads at most one or two specialists by path; `break-ui`/`fix-layout-shift` run automatically |
| 🤖 Codex CLI | `codex/` → `~/.codex`: `gpt-6.1-terra` at `low` (picked in Codex after the ChatGPT Pro plan came back on 2026-12-03), compact at 217k, no approvals, full-access sandbox, same quality and design rules |
| 🐍 Main tool | `ipython`, Unharnessed's persistent Python REPL |
| 🛡️ Safety | every ipython cell passes through `megai-action-boundary` (also a `PreToolUse` hook in Claude Code and Codex); `megai-test-guard` blocks weakening dev pushes |
| ✅ Verification | "done" is a claim: pass/fail criteria first, a root `CHECKS.md` per project (one line per mistake caught once), an independent read-only checker that reads `CHECKS.md` and defaults to no, proof on every pass plus a `NOT CHECKED:` line, `KEY ASSUMPTIONS:` (money, personal data, user data, user-facing flows) listed first, 3 rounds max. Same rules in Pi, Codex and Claude Code |
| 🏭 Factory | `/factory` runs Brokan todo/doing; `factory.json` gates every candidate through an independent read-only reviewer (`auto`: the other model family than the writer) before dev |
| 🧠 Memory | **Engram** is the only durable memory (`mem_search` / `mem_save`); agentmemory is retired |
| 📡 Session history | **Beacon**, local only: Pi, Claude Code and Codex sessions in one trace log, read through the `beacon` MCP |
| 🧭 Model routing | `megai-model-router` picks the model per prompt: DeepSeek Flash for fast work, GPT-6.2 Sol high for deep work, xhigh for critical work (`/route`) |
| 🧩 Contents | 13 extensions · 118 skills · 5 prompts (4 enabled: mdev, prdev, grill, stretch) · 5 MCP servers · 0 custom providers · 1 local package |
| 🌱 History | one commit per snapshot on `pi` |

## 🆕 What changed (snapshot 2026-12-03, model per task)

megai#1621. The model now follows the task, on the Mac and on the worker. Basis: `benchmark/pi-routing`. On bounded bugfix/refactor the DeepSeek worker was about 2x faster than GPT. GPT did better on new features, and a GPT review caught the DeepSeek feature defects.

| | Change |
|---|---|
| 🧭 | **`megai-model-router` extension**: classifies each prompt using only the user's own words (code and pasted blocks are ignored) into `fast` (`opencode-go/deepseek-v4.1-flash` high), `deep` (`openai-codex/gpt-6.2-sol` high) or `critical` (GPT Sol xhigh). Fast: questions, summaries, git/test runs, docs, plain bugfixes. Deep: features, planning, UI, auth/money/security/data/production. Critical: `/stretch`, audits, formal acceptance. Follow-ups and prompts with no signal keep the model. It moves down only for a clearly light prompt, because a switch costs the prompt cache. It picks a larger window when the context no longer fits. On 401/402/403/429 or repeated 5xx it skips the provider for 10 minutes and moves the session to the fallback tier. It stays off for `--model`/`--provider` runs (Factory workers, reviewers, benchmarks, delegates), during Factory work, after a manual `/model`, and with `MEGAI_MODEL_ROUTER=0`. `/route` shows and changes it. Its log holds metadata only. It is hard off for `--model`/`--provider`, `MEGAI_MODEL_ROUTER=0` and Factory workers (`/route` cannot override that). No path switches while Factory is busy. A target that cannot be selected falls back for the same prompt. Context fit counts the incoming prompt and overrides keeping the model. Factory and the router exclude each other: the router never switches while Factory is busy, and Factory waits for a router switch in flight before it starts. A manual pick during a router switch wins. A prompt sent during an active run is not routed. A provider that recovers ends its cooldown. Templates, skills and images count toward context fit. Invalid config entries fall back to the defaults. Factory `auto` decides the model family from the model id. Tests: `node --test router-core.test.mjs index.test.mjs` (33; the extension is driven with a fake Pi API) and Factory `review-auto.test.mjs` (3) |
| 🏭 | **Factory**: `review.model: "auto"` reviews with the other family than the writer (GPT Sol medium for DeepSeek, DeepSeek high for GPT). Factory exposes a busy flag, so the router never switches mid-run (a model change pauses parallel Factory) |
| 📋 | **`AGENTS.md`** (synced to Claude Code, Codex and the worker): a task-to-model table for delegate lanes, a cross-family reviewer, and a rerun on the other family when a provider fails |
| 🔒 | **Every non-Claude model only through Pi**: GPT/Codex, DeepSeek, Gemini/Antigravity and the rest run only as Pi agents or `pi` processes. The `codex`, `antigravity`, `cursor`, `opencode` and other CLI-driver providers, and the `codex` CLI itself, are not used for task work unless the user names them. Claude keeps its native subagents. Applies on the Mac and the worker |
| 🖥️ | **Worker**: the router, the routing table and the Factory busy flag are installed. The worker's older Factory has no review gate yet. Checked live on both machines: `payment webhook qo'sh` → `openai-codex/gpt-6.2-sol:high`, a question stays on DeepSeek, and `--model` is never overridden |

## Earlier: snapshot 2026-12-03, ChatGPT Pro is back

megai#1620. The ChatGPT plan that lapsed on 2026-11-26 (megai#1605) is active again as Pro.

| | Change |
|---|---|
| 🔑 | **Logged in on both machines**: on the Mac, Pi `openai-codex` and Codex were logged in again. On the worker, Pi's stale `openai-codex` token refreshed itself, and Codex had already been logged in. Each machine keeps its own token family, so their refreshes don't invalidate each other. Checked with one echo call each: Mac Pi `gpt-6.2-sol`, worker Pi `gpt-6.2-sol`, worker Codex `gpt-5.6-terra` |
| 🧭 | **Model routing** (`AGENTS.md`, synced to Claude Code, Codex and the worker's Pi): real implementation lanes use `openai-codex/gpt-6.2-sol` at `high`. Light lanes, and any lane where `openai-codex` fails, use `opencode-go/deepseek-v4.1-flash`. The id is `openai-codex/...`; the old `openai/...` provider has no subscription |
| ⚙️ | `enabledModels` adds `openai-codex/gpt-6.2-sol` and `openai-codex/gpt-6.1-terra`. The startup default and thinking level are unchanged, and the Factory reviewer stays on deepseek |
| 🤖 | Codex CLI on the Mac: `gpt-6.1-terra` at `low` (chosen in Codex's model migration prompt), and MEGAI is trusted |

## Earlier: snapshot 2026-12-03, /stretch prompt

megai#1619. From @poteto's "your prompts should feel a little delusional" and @mjtechguy's result with it (190x faster, 74% less Go, accuracy 1.000 on a labelled corpus). Their gain came from a bold goal checked against a benchmark and a corpus, so the prompt makes those two steps mandatory. The global rules ("smallest complete change") are unchanged.

| | Change |
|---|---|
| 🚀 | **`/stretch` prompt** (user-invoked only): an order-of-magnitude goal for the named target (speed, lines deleted, every fixed bug as a property test, invariants proven or broken). Before any edit: a baseline measurement and an executable oracle (tests, property tests, regression tests from past bugs, golden or differential checks) that passes on the baseline. Big changes are tried one at a time and kept only when the oracle passes and the gain beats the noise; weakening a test scores zero. The report carries a before/after table with commands and SHAs, plus `NOT CHECKED:`. Synced to Claude Code (`/stretch`) and Codex (`$stretch`) |

## Earlier: snapshot 2026-12-03, crit review surface

Follows megai#1609. The crit skills shipped in the previous snapshot. This one adds what they need to work safely.

| | Change |
|---|---|
| 💬 | **`crit/install-crit.sh`** (new `install.sh` step `crit`): installs crit [tomasz-tomczyk/crit](https://github.com/tomasz-tomczyk/crit) **v0.24.0** (MIT). The script keeps a pinned crit already on PATH (Homebrew). Otherwise it downloads the release build for the platform and checks it against a sha256 pinned in the script (darwin/linux, arm64/amd64). To update crit, change `VERSION` and `sha256_for`, then run it again |
| 🔒 | **Sharing off**: the global `~/.crit.config.json` gets `share_targets: []`, so `crit share` says "sharing is disabled" and no review leaves the machine. A repo's `.crit.config.json` cannot turn sharing back on (the script checks this on every run). It also sets `no_update_check`, an empty `agent_cmd` (no "Send to agent") and host `127.0.0.1` |
| 🧩 | **Each agent gets its own skill variant**, generated by `crit install pi\|claude-code\|codex` in a throwaway repo and `HOME`. The script stops before any change if crit writes to the real home. Claude Code's variant waits on the review in the background, Pi's and Codex's in the foreground. `megai-agent-sync` keeps the differing copies, and the script checks the contents. **No plan hooks**: the Claude marketplace plugin (`ExitPlanMode`) and `crit install codex-plugin` (Stop hook) would make agents wait for a human, so they stay out |
| 🔁 | **`megai-crit-findings <report.md>`**: posts `megai-change-review` findings as crit inline comments on their `Where: file:line`. Anchors outside the repository or past the end of a file become review-level comments, terminal escapes are stripped, and if crit rejects the whole batch the findings are posted one by one. A sentence about it was added to step 1 of `megai-change-review`'s "Act on the report". Tests: `python3 -m unittest crit/test_megai_crit_findings.py` (13, including one against the real crit) |
| 🧪 | Checked on the Mac and the worker: `crit --version` 0.24.0, `crit share` refused, `megai-agent-sync --check` reports 0 changes, no crit hook in any agent config. The installer was tested against: a fresh `HOME` with the download path, `~/.local/bin` missing from PATH, an older crit on PATH, and crit writing to the real home. It stops before any change in all of them. Three rounds of `megai-change-review` (no high finding left) and `diff-security` (0 findings) |

## Earlier: snapshot 2026-12-03, Go impact for review

| | Change |
|---|---|
| 🕸️ | **`megai-change-review` Impact (Go)**: `blast/` (`megai-blast`, SSA + VTA call graph from `golang.org/x/tools` v0.52.0) maps every changed Go function (generic code through its instances) to the routes, `main`s and package inits that reach it, up to 10 shortest paths each; `tools/` and generated files are left out. The packet gets `## Impact (computed call graph; informational)`: data for the reviewer, never a gate (8k chars, redacted). Repos without a root `go.mod`, or changes without non-test `.go` files, are untouched; `--impact off` skips it |
| 🔒 | Runs offline on the clean export: `GOPROXY=off`, `-mod=readonly`, `GOWORK=off`, `GOTOOLCHAIN=local`, `CGO_ENABLED=0`, `GOMEMLIMIT=1GiB`, only Go's own variables in its environment, a 90 s limit and an internal `go list` deadline. No toolchain, a build or load error, packages that do not type-check or a timeout give one line `Impact: unavailable (<reason>)` and the review goes on |
| 🧰 | `install.sh` step `skillruntime` now also downloads `golang.org/x/tools` once and prebuilds `~/.cache/megai/megai-blast-<hash>` (needs Go 1.26+; without Go the review says `Impact: unavailable`) |
| 🧪 | Pilot on ADAM backend-v2 (109 packages, megai#1608): 15/15 recent commits analysed in 0.8–1.4 s warm (≤ 24 s cold) at ≤ 463 MiB RSS; sampled function → entry-point paths confirmed in code 10/10 and, on the final build, 9/10 (the miss: an `err.Error()` interface call linked to every error type); 280 routes found outside `tools/`, 279 (99.6%) with a literal pattern. With and without Impact on 3 commits (same model and goal): on one, only the Impact run found a high (a payment callback during a charge can apply a collection twice, now adam#1612); on one, both found the same high and the Impact run added a caller-side issue; on one, the run without Impact found more. Tests: `node --test review-core.test.mjs`, `(cd blast && go test ./...)`, `bash test-impact.sh` |

## Earlier: snapshot 2026-12-03, review tools and model routing

| | Change |
|---|---|
| 💬 | **Crit skills**: `crit` (inline review of a diff, plan, live page or HTML file with human comments), `crit-cli` (agents write or answer crit comments, share/pull/push reviews; not user-invocable) and `crit-story`. `crit` and `crit-story` run only when asked by name; `crit-cli` is model-only (not user-invocable). They need the `crit` CLI (`brew`). Vendored without a LICENSE or `.source` pin |
| 🔍 | **Open Code Review** ([alibaba/open-code-review](https://github.com/alibaba/open-code-review) v1.14.7, Apache-2.0; pin in `.source`): `open-code-review` (OCR's own pipeline and model provider) and `open-code-review-delegate` (OCR picks files and rules, the host agent's model reviews). The model may pick them for review requests (their descriptions name OCR and native/delegate mode). A "MEGAI local rules" section in both: use the pinned `ocr` only (upstream install/upgrade lines replaced with stop-and-report), never a substitute for `megai-change-review`, no secrets in `--background` or the review payload. CLI pinned at `~/.local/share/open-code-review-cli` (binary checked against the release `sha256sum.txt`) on the Mac and the worker; PR mode also needs Python 3 and an authenticated `gh` |
| 🧑‍⚖️ | `megai-change-review` default reviewer is now `opencode-go/deepseek-v4.1-flash:high` (was `openai/gpt-6.2-sol:high`, which has no subscription) |
| 🧭 | `AGENTS.md`: every subagent/delegate is a Pi agent on `opencode-go/deepseek-v4.1-flash`; `openai/...` only when the user names one (ChatGPT plan lapsed 2026-11-26, megai#1605) |
| 🤖 | Codex CLI: `gpt-5.6-terra` at `xhigh`, auto-compact at 217k of its 272k window |
| ⏸️ | Kept out: `megai-change-review/blast` (a Go call-graph tool still being written, not wired into the review yet; shipped in the next snapshot) |

## Earlier: snapshot 2026-12-03, honest reports

Based on lucian's "2027 AI usage" article. Criteria first, the independent checker, `CHECKS.md` and independent expected values were already in place; two gaps were closed by extending existing bullets, no new ones.

| | Change |
|---|---|
| 🙈 | **`NOT CHECKED:` line**: after the `PASS` lines, the Brokan review note and the final report name what was not verified and why (or `none`), so a mocked, skipped or untested path is never hidden behind green passes |
| ⚠️ | **`KEY ASSUMPTIONS:` first**: assumptions touching money, personal data, existing user data or a user-facing flow lead the report and the Brokan note; autonomy is unchanged (still proceed, no extra questions) |


## Earlier: snapshot 2026-12-03, vendor skill packs

From EdgeFill's list of 20 official skill packs, only those that fit the stack in use (Go, Flutter/Android, Next.js, Python, Java, .NET, Rust). Supabase, GSAP, ClickHouse, Cloudflare, Remotion, dbt, Laravel, WordPress, Apify, Browserbase and the Google Cloud pack are not used here and stay out. Each skill keeps its upstream `LICENSE` and a `SOURCE` file with the pinned commit.

| | Change |
|---|---|
| 🤖 | **Android** ([android/skills](https://github.com/android/skills) at `7f7b217`, Apache-2.0): `agp-9-upgrade`, `play-policy-insights`, `android-intent-security`, `android-permissions-security`, `r8-analyzer` |
| 🟣 | **.NET** ([dotnet/skills](https://github.com/dotnet/skills) at `13a5df6`, MIT): `csharp-expert`, `dotnet-run-tests` (upstream `run-tests`, renamed so the name says .NET) |
| 🛡️ | **Trail of Bits** ([trailofbits/skills](https://github.com/trailofbits/skills) at `149d7b2`, CC BY-SA 4.0): `fp-check`, `variant-analysis`, `supply-chain-risk-auditor`, `sharp-edges`, `property-based-testing`, `rust-review` |
| 🎓 | **Jane Street** ([janestreet/agent_skills](https://github.com/janestreet/agent_skills) at `45a7e47`, MIT): `socratic-tutor`, only when you ask to be taught or quizzed |
| 🧪 | Routing checked: MEGAI `benchmark/skill-routing` has one case per skill with a forbidden near-miss; Claude haiku and Pi `deepseek-v4.1-flash` load each skill for its own request |

## Earlier: snapshot 2026-12-03, how-I-use-AI

Based on Matt Stockton's "How I Use AI Now". Only what the setup lacked; verification, Engram, Factory and plan-free work were already in place.

| | Change |
|---|---|
| 🔁 | **Fresh-session continuity**: a new session picks up earlier work from the Brokan task and its comments, Beacon `summarize_activity` and Engram, before asking the user |
| 🧠 | **One memory for three agents**: a fact Claude Code or Codex saves in its own memory is also saved to Engram (`mem_save`), so the others see it |
| 🗂️ | **Multi-repo systems**: sibling repos may be read freely (read-only); writes stay in the task worktree. Planning happens in the conversation, not in plan mode |
| ✂️ | **Rule-writing style**: rules, skills and prompts say what and why, give the how only where models get it wrong, and delete or merge a line before adding one |
| ❓ | **`/grill` prompt** (user-invoked only): the agent interviews you one question at a time, each with its recommended answer, checks code/Brokan/Engram first, and ends with pass/fail acceptance in the Brokan task. Synced to Claude Code (`/grill`) and Codex (`$grill`) |
| ⚙️ | Not changed: model and thinking levels (the article's "medium instead of extra high" needs a measured trial first) |

## Earlier: snapshot 2026-12-03, debugging loop and harness guard

Based on Matt Pocock's debugging loop ("Claude proves it with a test that failed first") and Google's "Practical Harness Engineering" codelab (deny → ask → allow, behavioral evals).

| | Change |
|---|---|
| 🐞 | **New skill `diagnosing-bugs`** ([mattpocock/skills](https://github.com/mattpocock/skills) at `fe3b143`, MIT, adapted): a one-command repro that goes red before any theory, minimise, 3-5 ranked falsifiable hypotheses (posted to Brokan, no waiting), one change at a time with tagged debug logs, the repro becomes the regression test, cleanup checklist. Heavy loops run on the worker |
| 🧪 | **New skill `tdd`** (same source, adapted): seams written into the Brokan acceptance with what each catches and misses, red before green one vertical slice at a time, no tautological or never-red tests, mocks only at system boundaries |
| ✅ | **`AGENTS.md` Verification**: bug fixes follow the repro → hypotheses → regression-test loop; expected values come from an independent source (literal, worked example, spec), never recomputed the way the code does |
| 🔍 | **`megai-change-review`**: a test whose expected value is recomputed like the code, or a bug-fix test that would pass without the fix, is a finding of at least medium |
| 🛡️ | **`megai-action-boundary`**: new `secret-exfil` category (curl/wget/nc/scp/rsync in the same step as `.env*`, private keys, `*.pem`/`*.key` or a private `~/.ssh` file; templates, `.pub`, `-i` and `--exclude` are ignored). Claude Code and Codex now use the same `classify()` through MEGAI `scripts/agent-hooks/action-boundary.mjs`: Claude asks (also in `bypassPermissions`), Codex denies (no `ask`); trusted in `codex/config.toml` |
| 📏 | **Measured**: skill-routing eval on Claude haiku, new cases x3: 12/12 (bug reports load `diagnosing-bugs`, test-first and tautology reviews load `tdd`); full set x1 with 0 forbidden loads. MEGAI dev `8a9e6a7` (hooks, `harness_evals.py`) and `1985bce` (routing cases) |
| ⏸️ | Left for its own snapshot: `open-code-review` skills, still being installed on the source Mac |

## Earlier: snapshot 2026-12-03, designer-me

Based on two posts: "delete ur design skills" (measure the model's baseline, then write only the gap) and "4 skills that kill AI slop" (Emil Kowalski, UI UX Pro Max, Vercel, Taste). Both apply: the packs stay installed and current, but only one small skill loads up front.

| | Change |
|---|---|
| 🎯 | **New skill `designer-me`**, written from a measured baseline: the same prompt ("todo list + canvas in one HTML file") on the default model with no skills gave tidy but generic UI (system font, zinc + indigo, gradient logo, sidebar + card, toolbar wrapping over the canvas on mobile). The skill lists exactly those defaults and what to do instead, the 9-point design mindset, a per-project taste kit (`design/reference/<style>.md`: two fonts, one icon set, palette, references, motion profile) and a finish step that renders 390/1440, empty and full |
| 🧭 | **Routing**: `AGENTS.md`, `APPEND_SYSTEM.md` and `rules/ui-design.md` require only `designer-me`; its table picks at most one or two specialists by path. `ui-taste`'s `find_refs.py` supplies references when the user gave none |
| 🙈 | **Specialists hidden from automatic selection** (`disable-model-invocation: true`, still available as commands): anti-ui-slop, ui-taste, interface-design, hallmark, unslop, design-taste-frontend, emil-design-eng, animate, mobile-native, web-design-guidelines, ai-design-check |
| 📦 | **Packs refreshed**: Emil Kowalski `emilkowalski/skills@f2a50de` (16 updated, new: ask-emil, choreograph, gestures, learn-taste, remove-animations); `ui-ux-pro-max@5b829a2`; Vercel `agent-skills@5a37a63` React skills (react-best-practices, composition-patterns, react-view-transitions, react-native-skills). Pi's own adaptations of web-design-guidelines and design-taste-frontend are kept |
| 🧪 | **New auto checks**: `break-ui` (worst-case data) and `fix-layout-shift` (slow-network shifts, before/after video). `fix-layout-shift` runs its script in place; on a new Mac run `npm ci` in `skills/fix-layout-shift/scripts` and `node_modules/.bin/playwright-core install ffmpeg` |
| 📏 | **Measured**: skill-routing eval on Pi (`opencode-go/deepseek-v4.1-flash`, 9 cases x2) 18/18 pass; a Flutter fix loads only designer-me (~1.9k tokens), a modal animation designer-me + animate, non-UI questions load nothing |
| 🧹 | Free providers `coarena` and `oneaiapikey` removed; `enabledModels` limits cycling to `opencode-go/deepseek-v4.1-flash`; `numes` credentials removed |

## Earlier: snapshot 2026-12-03, verification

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
| 💬 | **crit** | `crit/install-crit.sh`: sha256-pinned crit v0.24.0, sharing off, Claude Code/Codex skill variants, `megai-crit-findings`. |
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

1. 🤖 Optional: `pi-bolt`, `/login`, **OpenAI** (ChatGPT). Since the plan lapsed on 2026-11-26 (megai#1605) nothing depends on it; the default model is OpenCode Go (step 8).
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
8. 🔑 OpenCode Go (the default and only enabled model): add its key to `~/.pi/agent/auth.json` as `"opencode-go": {"type": "api_key", "key": "..."}`.
9. 🤖 Codex CLI: `codex login`. Its config runs with no approvals and no sandbox, so use it in git repos.
10. 🔎 **Open Code Review CLI** (the script does not install it; both OCR skills report a missing `ocr` instead of installing it): `npm install --prefix ~/.local/share/open-code-review-cli --ignore-scripts --save-exact @alibaba-group/open-code-review@1.14.7`, check the native binary against the v1.14.7 release `sha256sum.txt`, and point `~/.local/bin/ocr` at it with `OCR_NO_UPDATE=1` (details in `agent/skills/open-code-review/.source`). Native mode also needs `ocr config provider`; delegate mode does not.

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
│                      📡 beacon · 🎯 opencode-single-model · 🧭 megai-model-router
├── local-packages/    pi-agy-acp 0.2.0 (Antigravity ACP, MIT)
├── prompts/           mdev · prdev · rwbrowser · grill · stretch
├── rules/             trigger-loaded parts of AGENTS.md (worker, coworktree, ui-design, …)
├── skills/            118 skills (new: 💬 crit, crit-cli, crit-story · 🔍 open-code-review, open-code-review-delegate)
├── models.json        no custom providers (opencode-go comes from its extension; key in auth.json)
├── mcp.json           📋 brokan · 🧠 engram · 🎨 figma-console · 🛡️ securitycontext · 📡 beacon
├── npm/               package.json + package-lock.json
└── uh-kernel/         requirements.txt + SOURCE (kernel recipe)
extras/
├── agentmemory-package/   lockfile for the retired agentmemory MCP (export.sh still copies it)
├── figma-console-mcp/     lockfile for the Figma MCP
└── config/billion-context/billion-context.json   subagents off, no auto-update
codex/                 → ~/.codex: config.toml (tokens as ${VAR}), AGENTS.md, keep-going Stop hook
                         (Claude Code's ~/.claude/CLAUDE.md is generated from agent/ by `megai-agent-sync`, MEGAI dev)
crit/                  💬 install-crit.sh (pinned crit CLI, sharing off, per-agent skills) · megai-crit-findings · tests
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
