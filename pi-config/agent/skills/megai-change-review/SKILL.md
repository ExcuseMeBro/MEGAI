---
name: megai-change-review
description: Independent pre-delivery review of a committed code change — merge risk, change stack reading order, blast radius from external input to sinks, and at most 8 severity-ranked findings that passing tests miss. Use after tests pass and before delivering any non-trivial agent-written change; pairs with diff-security.
---

# Change review

Goal: catch what green tests miss, before delivery, without the author grading their own work.
The author's context is biased toward its own plan, so the review runs in a **fresh, read-only Pi
process** that sees only the goal, the diff and the repository.

## When

- After the task's tests pass and the change is committed in the task worktree, before sync/merge/push.
- Skip only for docs-only or single-line mechanical changes; say "review: skipped (docs-only)".

## Run

From the task worktree root:

```sh
node ~/.pi/agent/skills/megai-change-review/review.mjs --base <remote>/dev --goal-file <acceptance.md> --fail-on high
```

- `--base`: the branch the task started from (`origin/dev`, or the snapshot branch such as `origin/for-ustama`).
- `--goal-file`: the Brokan task's scope and acceptance criteria (no secrets). Without it the commit messages are the goal.
- `--model`: default `opencode-go/deepseek-v4.1-flash:high`. Name another model explicitly if you need one, for example a second
  reviewer from a different model family for a **High** risk change. Never substitute silently.
- `--packet-only`: build the packet and stop (to inspect what the reviewer will see).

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

Exit codes: `0` report written; `3` with `--fail-on`: a finding at or above it, a FAIL check or a check removed without
`Checks-Change:`; `2` setup error, malformed report or cut/unreadable `CHECKS.md` (rerun once; if it fails again,
review the diff yourself with the same template and say so).

## Act on the report

1. Read `report.md`. Treat every finding as a claim to verify in code, not as a fact.
2. For each **critical/high** finding that holds: write the failing test first, then the smallest fix, rerun affected tests.
   If it does not hold, write one line of evidence (file:line, test name) why.
3. Medium/low: fix when cheap and in scope; otherwise note it in the Brokan task.
4. Re-run the review only when the fix changed behavior beyond the finding or a check failed. At most 3 review
   rounds; after that record the exact blocker in Brokan and report instead of looping.
5. Record one line in the delivery note / Brokan comment:
   `review: risk <R>; <n> findings (<k> high) — <fixed / rebutted / noted>; checks <p> pass / <f> fail / <n> n/a; reviewer <model>; head <sha>`.

The report format (risk line, change stack, blast radius, ranked findings with where/scenario/tests/fix, verdict) is
fixed in `review-core.mjs` so reports are comparable across tasks.

## Gotchas

Real agent mistakes only. When you make or see one this skill should have prevented, add one line here with its
source task (no source, no line), and delete a line once the skill or tool rules it out.

- The default `opencode-go/deepseek-v4.1-flash` needs a Pi login (opencode-go). When it is missing, write `review: unavailable (model not logged in)` in the note; do not switch to another model silently (megai#1440).
