---
name: megai-change-review
description: Independent pre-delivery review of a committed code change — merge risk, change stack reading order, blast radius from external input to sinks, and at most 8 severity-ranked findings that passing tests miss. Use once before delivery only for a change in a risk area (auth, money, secrets, migrations, infra, installers, guards) or over ~400 changed lines; small low-risk changes skip it.
---

# Change review

Goal: catch what green tests miss, before delivery, without the author grading their own work.
The author's context is biased toward its own plan, so the review runs in a **fresh, read-only Pi
process** that sees only the goal, the diff and the repository.

## When

- Only for a change in a risk area (auth/permissions, money/payments, secrets/crypto, untrusted-input parsing,
  data/schema migrations, production deploy/infra, installers, guards, acceptance gates) or over about 400 changed
  non-test lines. Run it once, on the final committed candidate, before sync/merge/push.
- Everything else takes the light path (AGENTS.md Verification): say `review: skipped (light path)`.

## Run

From the task worktree root:

```sh
node ~/.pi/agent/skills/megai-change-review/review.mjs --base <remote>/dev --goal-file <acceptance.md> --fail-on critical
```

- `--base`: the branch the task started from (`origin/dev`, or the snapshot branch such as `origin/for-ustama`).
- `--goal-file`: the Brokan task's scope and acceptance criteria (no secrets). Without it the commit messages are the goal.
- `--model`: default `opencode-go/deepseek-v4.1-flash:high`. Name another model explicitly if you need one, for example a second
  reviewer from a different model family for a **High** risk change. Never substitute silently.
- `--fallback-model`: default `openai-codex/gpt-6.2-sol:medium` (the other family). Used once, and named in the output,
  only when the provider refuses the request (quota, rate limit, missing or rejected key); `off` disables it. Any
  reviewer failure prints the tail of its stderr.
- `--packet-only`: build the packet and stop (to inspect what the reviewer will see).
- `--impact auto|off`: the Go call-graph Impact section (default `auto`; see below).

The packet orders files into a change stack (contracts → core logic → wiring/I/O → UI → tests → docs), drops lockfiles
and generated files, cuts large diffs (20k chars per file, 120k diff, 140k packet; the reviewer reads the rest itself)
and redacts secret-looking lines and private-key blocks in every section (goal, stat, diff). Packet and report are
written `0600` into a fresh temp folder.

Isolation: base and head are pinned to SHAs once; Git runs without external diff, textconv or fsmonitor helpers, and
there is no worktree status check. The reviewer works in a clean `git archive` export of the pinned commit (no
untracked, ignored or uncommitted files). The commit's own `.pi/` is renamed to `_pi_from_commit/` (readable, inert),
and a review-only `.pi/APPEND_SYSTEM.md` replaces the author's global one, so no author rules, `AGENTS.md`, skills,
extensions, MCP servers or project packages reach the reviewer (`--offline --approve --no-extensions --no-skills
--no-context-files --no-prompt-templates --no-mcp`, tools `read,grep,find,ls`; system prompt ~2k chars instead of ~7k).
The model must be an exact `provider/id` row in `pi --list-models`, checked with the same isolation.
Residual risk (accepted): `read` still accepts absolute paths outside the export and can reopen a committed file whose
secret was redacted in the packet. The reviewer has no write, shell or network tool, and its provider is the one the
author session (with `bash`) already uses.

Security context: when the head commit has a `SECURITY_CONTEXT.md` (see the `security-context` skill) at the root
or in a zone folder that contains a changed file, the packet includes it (up to 3 files, 16k chars, redacted), and
the reviewer checks the change against its trust boundaries, blessed primitives and Stop-and-Flag rules.

Project checks: when the base or head commit has a root `CHECKS.md` (the project's standing pass/fail checks, one
line per mistake caught once; see AGENTS.md Verification), the packet includes it (approved base first, a changed
head after it; 8k chars each, redacted) and numbers every check as `C1`, `C2`, …. The reviewer must answer each one
exactly once in `## Checks` as `- PASS|FAIL|N/A C<n> — <evidence or reason>`; default is no. A missing, duplicated,
unknown or evidence-less answer makes the report malformed (exit `2`), and so does a cut or unreadable `CHECKS.md`.
With `--fail-on`, a FAIL exits `3`, and so does a change that removes or rewrites a check, judged against the merge
base (so checks another task added to the base later do not count), unless a commit in the range carries
`Checks-Change: <reason>` (at least 4 characters, the user's approval).

Impact (Go only): when the head has a root `go.mod` and the change touches non-test `.go` files, `blast/` (`megai-blast`,
SSA + VTA call graph from `golang.org/x/tools`) maps each changed function to the entry points that reach it: `main`,
package inits and `Handle`/`HandleFunc`/`Path` routes (helper closures are expanded per call; `tools/` and generated
files are left out), with up to 10 shortest paths each. The packet gets `## Impact (computed call graph; informational)`: data for the reviewer, never a gate
(8k chars, redacted). It runs on the clean export, offline (`GOPROXY=off -mod=readonly GOWORK=off GOTOOLCHAIN=local
CGO_ENABLED=0`, `GOMEMLIMIT=1GiB`, 90 s). Any failure (no toolchain, build or load error, changed packages that do not
type-check, timeout) becomes one line `Impact: unavailable (<reason>)` and the review continues. The binary is cached as
`~/.cache/megai/megai-blast-<source hash>` and built on first use from the local module cache; the MEGAI `pi` install
step prebuilds it. `--impact off` skips it. Tests: `node --test review-core.test.mjs`, `(cd blast && go test ./...)`, `bash test-impact.sh`, `bash test-sleep.sh` (reviewer timer). `--timeout-min` (default 15) counts awake time (the monotonic clock, which stops while the Mac sleeps); a reviewer stopped by the timeout after a sleep, when its model connection is usually dead, gets one fresh attempt. A reviewer that times out on its last attempt ends the review with exit 4 (no verdict; Factory does not start another one). Known limits: reflection and calls the call graph cannot see are missed;
callbacks passed through one shared function are filtered per argument, but an interface call such as `err.Error()`
still links to every implementation, so a path can be infeasible (1 of 10 sampled on backend-v2).

Exit codes: `0` report written; `3` with `--fail-on`: a finding at or above it, a FAIL check or a check removed without
`Checks-Change:`; `2` setup error, malformed report or cut/unreadable `CHECKS.md`; `4` reviewer timed out. Exit 2 or 4 is not a
blocker and is never rerun: write `review: unavailable (<reason>)` under NOT CHECKED and deliver on your own diff review.

## Act on the report

1. Read `report.md`. Treat every finding as a claim to verify in code, not as a fact. When a human reviews the change in Crit (`/crit`), `megai-crit-findings <report.md>` posts the findings as inline comments.
2. **Critical** that holds: failing test first, smallest fix, rerun affected tests. This, or a FAIL check, is the
   only thing that blocks delivery.
3. **High** that holds: fix it the same way when it is in scope; otherwise note it in the Brokan task. A high that
   does not hold gets one line of evidence (file:line, test name). Highs do not block and do not trigger a rerun.
4. Medium/low: fix only when cheap and in scope; otherwise ignore or note.
5. At most one re-review, and only after fixing a critical or a FAIL check. Never rerun to get a better verdict:
   a fresh run finds fresh nits, and that loop cost more time than it saved (megai#1790: 1,270 runs in 3 days).
6. Record one line in the delivery note / Brokan comment:
   `review: risk <R>; <n> findings (<k> critical, <h> high) — <fixed / rebutted / noted>; checks <p> pass / <f> fail / <n> n/a; reviewer <model>; head <sha>`.

The report format (risk line, change stack, blast radius, ranked findings with where/scenario/tests/fix, verdict) is
fixed in `review-core.mjs` so reports are comparable across tasks.

## Gotchas

Real agent mistakes only. When you make or see one this skill should have prevented, add one line here with its
source task (no source, no line), and delete a line once the skill or tool rules it out.

- The default `opencode-go/deepseek-v4.1-flash` needs a Pi login (opencode-go). When it is missing, write `review: unavailable (model not logged in)` in the note; do not switch to another model silently (megai#1440).
