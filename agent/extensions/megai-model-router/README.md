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
- Fenced code and pasted blocks are data: only the user's own words are classified.
- If the conversation no longer fits the target model's window (85%), it picks the tier with
  the larger window (DeepSeek, 1M).
- A provider answering 401/402/403/429 (or three 5xx in two minutes) is skipped for 10
  minutes (429 honours `retry-after`). When the running session's provider fails, it moves
  to the fallback tier after the run settles and says so.
- It stays off when the model came from the command line (`--model`/`--provider`: Factory
  workers, reviewers, benchmarks, delegates), inside Factory runs, with
  `MEGAI_MODEL_ROUTER=0`, and for the rest of a session once you pick a model or thinking
  level yourself.
- `/route` shows the state; `/route auto|off|fast|deep|critical` changes it.
- Each decision is logged as metadata only (tier, rule ids, from/to; never prompt text) to
  `~/.pi/agent/logs/model-router.jsonl` (rotated at 1 MB).

Factory's `review.model: "auto"` in `factory.json` picks the reviewer from the other family
than the writer (GPT Sol medium for a DeepSeek writer, DeepSeek high for a GPT writer).

Tests: `node --test router-core.test.mjs`.
