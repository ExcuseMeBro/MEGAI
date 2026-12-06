# megai-model-router

Picks the Pi session model for each prompt, so heavy work gets GPT and everything else
stays on the fast, cheap DeepSeek. Tiers live in `config.json`:

| Tier | Model | Gets |
|---|---|---|
| `fast` | `opencode-go/deepseek-v4.1-flash` high | questions, explanations, summaries, git/test runs, docs, typos, plain bugfixes and edits outside risky or UI code, `/mdev`, `/prdev` |
| `deep` | `openai-codex/gpt-6.2-sol` high | new features, building or connecting something, planning and architecture, `/grill`, any change touching auth, money, security, data/schema/migrations, production or UI, long action specs |
| `critical` | `openai-codex/gpt-6.2-sol` xhigh | `/stretch`, security audits and pen-tests, formal acceptance, proving invariants |

Basis: `benchmark/pi-routing` (DeepSeek worker about 2x faster than GPT on bounded
bugfix/refactor, GPT better on new features; GPT review caught the DeepSeek feature defects).

Rules that keep it from getting in the way:

- No signal and short follow-ups ("ha", "davom et", "ok") keep the current model. It moves
  up whenever a prompt needs it, and down only for a clearly light prompt (a pure question,
  summary or git/test run), because every switch costs the prompt cache.
- Fenced code and `<pasted_content>` blocks are data, and keywords are read from the first
  1200 characters only. Pi expands an ordinary terminal paste before extensions see it, so
  an unfenced paste placed early in a prompt can still affect the tier.
- If the conversation no longer fits the target model's window (85%), it picks the tier with
  the larger window (DeepSeek, 1M).
- A provider answering 401/402/403/429 (or three 5xx in two minutes), over HTTP or as a quota/auth/outage
  error inside the stream (counted once per request), is skipped for 10
  minutes (429 honours `retry-after`). When the running session's provider fails, it moves
  to the fallback tier after the run settles and says so.
- Cooldowns are shared by all Pi sessions through `~/.pi/agent/state/megai-router-health.json`
  (`{ provider: untilMs }` only; directory 0700, file 0600, written via temp + rename, re-read when it
  changes, expired entries pruned on write). A new session skips a provider whose quota another
  session already hit; a successful answer clears it for everyone. A missing or corrupt file counts as empty.
- Hard off for the whole process when the model came from the command line
  (`--model`/`--provider`: Factory workers, reviewers, benchmarks, delegates), with
  `MEGAI_MODEL_ROUTER=0`, or in a Factory worker; `/route` cannot turn it on there.
  Soft off for the rest of a session once you pick a model or thinking level yourself, also
  during a pending switch (your pick wins; `/route auto` resumes). One switch at a time. No switch
  happens while Factory is busy, and Factory does not start while the router is switching.
- A target that cannot be selected (no login, not in the registry, an error) is put in
  cooldown and the same prompt goes to the fallback tier.
- Context fit is checked with the incoming prompt counted, and it overrides keeping the model. A prompt
  template or skill command counts with its file (from `pi.getCommands()`, so only what Pi loaded; regular
  files only) and one copy of the arguments per `$1`/`$@`/`$ARGUMENTS`/`${...}` substitution.
- `/route` shows the state; `/route auto|off|fast|deep|critical` changes it.
- Each decision is logged as metadata only (tier, rule ids, from/to; never prompt text) to
  `~/.pi/agent/logs/model-router.jsonl` (rotated at 1 MB).

Factory's `review.model: "auto"` in `factory.json` picks the reviewer from the other family
than the writer (GPT Sol medium for a DeepSeek writer, DeepSeek high for a GPT writer).

Tests: `node --test router-core.test.mjs index.test.mjs` (index.test drives the extension with a fake Pi API and is hermetic: `MEGAI_ROUTER_CONFIG` and `MEGAI_ROUTER_STATE_DIR` point it at DEFAULT_CONFIG and a temp state dir, so the installed `config.json` does not matter); Factory's reviewer: `node --test ../megai-factory/review-auto.test.mjs`.
