# One-file regression repair: include the target on the first turn?

**This trial covers small, authorized Python repair handoffs only.** See the separate
[polyglot large-file experiment](polyglot.md) for range handoffs. For a necessary Pi CLI
invocation put `@target.py` before the prompt. Don't start a session for this.
If complete current source is already present, use it as data rather than asking
for the same file. See [operating limits](../../docs/team.md#short-paths-for-agents).

## Paired trial (megai#2280)

20 different single-function regressions in real CPython 3.9.6 standard library
source, not 20 production issues. Each mutation fails at least one differential
test. One serial pair per case, alternating read-first and attach-first, on the
same Mac (arm64), Pi 1.10.0, openai-codex/gpt-6.3-astra high. Forty fresh CLI
processes, no retries or discarded trials. Both arms received the identical
symptom and tool instructions. A read the file via a tool; B supplied it using
Pi's native attachment. The source is small (max 1,780 bytes); the 2 KiB policy
is a conservative scope limit, not a measured crossover.

| Metric | A: read | B: attach |
|---|---:|---:|
| Total Pi wall time (s) | 217.363 | 157.435 |
| Separate verification (s) | 0.830 | 0.841 |
| Total incl. verification (s) | 218.193 | 158.276 |
| Median incl. verification (s) | 10.0085 | 7.396 |
| Assistant responses | 64 | 40 |
| Input / output | 32,280 / 1,944 | 31,583 / 1,187 |
| Cache read / write | 61,568 / 0 | 30,017 / 0 |
| Total tokens incl. cache | 95,792 | 62,787 |
| Exact restorations | 20/20 | 20/20 |
| Differential cases passed | 2,428 | 2,428 |

B won 17/20 (8/10 AB, 9/10 BA), including verification. Slower on both
colorsys tasks and the trailing-zero counter. Preselected rule: at least 15
wins, lower median, no quality or aggregate total-token regression. Total
elapsed time fell 27.46%, median 26.10%, total tokens 34.45%. Most token
savings are repeated cached input, **not** a billing estimate. Provider load,
cache hits and reasoning vary. Discovery, handoff preparation outside Pi, project
gates, delivery, large files and other languages were not benchmarked. The
measurement is not model generation speed or a full-project performance claim.

## Recheck offline

From the repo root on the same Xcode Python: `/usr/bin/python3 -B benchmark/pi-repairs/report.py`.
Also run `/usr/bin/python3 -B benchmark/pi-repairs/test_report.py` for tamper cases.
No model calls. Checks the ordered [run ledger](records.csv), hashes against the
installed originals, token arithmetic, red controls (615 failures per arm), test
counts and adoption rule. Other stdlib revisions may not match. This cannot
reconstruct provider timing or independently attest the original sessions.
Provenance columns were joined after collection: run = unique trial directory
(not a provider ID), hashes from the unchanged fixture generator, Pi version
from preflight, thinking from pinned CLI arguments. The collector required
provider/model on every assistant response, normal stop and exit 0 before
recording a run. No transcripts, host paths or provider session IDs retained.

## Reproduce with model access (consumes quota)

Use a private scratch directory and only these public fixtures. For each zero-based
index in [cases.py](cases.py), `fixture(index)` returns the reference, mutated
source and prompt. In a **new empty directory per arm**, write that source as
UTF-8 `target.py`. Run A then B for even indices and B then A for odd ones.
Unset PI_SESSION_ID and PI_SESSION_FILE. Pass the prompt as one literal argv
element; never interpolate source into shell syntax. The following is B; for A
omit only the `@target.py` argument:

```sh
pi --mode json -p --provider openai-codex --model gpt-6.3-astra --thinking high \
  --no-session --no-extensions --no-mcp --no-skills --no-prompt-templates \
  --no-themes --no-context-files --tools read,edit --no-approve @target.py "$prompt"
```

Time process launch through exit with a monotonic clock, 120 s deadline per
session. Require success and final stop. Sum usage from assistant message_end
events only; record tool_execution_start names and SHA-256 of the edited bytes.
Time verification separately in the same order: read and hash the result,
pipe it to `/usr/bin/python3 -B verify.py INDEX` in this directory. Round each
duration to nearest ms. No generated code is executed: require byte equality,
then compare the known clean and mutated fixtures to the installed function
(including exception types). Count nonidentical results as failures, even if
potentially equivalent. Do not discard timeouts, failed edits or extra reads.

Text handoff parity was checked separately, not pooled with B: the bounded
`megai-context --repair` format preserved all 20 fixtures. Two extra Pi sessions
(same options, relative-path packet prepended instead of native attachment,
indices 7 and 19) each used just edit, restored exact source and passed 47
checks combined. No timing claim for this variant or the Linux host.
