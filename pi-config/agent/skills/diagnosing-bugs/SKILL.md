---
name: diagnosing-bugs
description: Diagnosis loop for bugs, failing or flaky tests and performance regressions - a one-command repro that goes red before any theory, 3-5 ranked hypotheses tested one change at a time, the repro locked in as a regression test. Use when the user reports something broken, throwing, failing, wrong or slow, says "debug this", "diagnose", "fix this bug", "xato", "ishlamayapti", "buzildi", or before claiming a bug is fixed.
---

# Diagnosing Bugs

Adapted from Matt Pocock's `diagnosing-bugs` (mattpocock/skills, MIT; see `.source`). A discipline for
bugs: no theory before a red repro, no "fixed" without that repro going green. Skip a phase only with
a stated reason.

MEGAI fit: the user's autonomy rules apply. Nothing here waits for an answer. Checkpoints the original
shows to the user go into the Brokan task as a note (or into the final report when there is no task),
and work continues. Heavy loops (full suites, builds, type-checks) run on the shared worker
(`worker run`) in fleet mode `mac+worker` or `auto`, otherwise on the Mac under the local heavy-job rules; databases on Kiri; the Mac runs light, fast loops.

When exploring the codebase, read `GLOSSARY.md`, ADRs and `CHECKS.md` if they exist.

## Redact

You will show commands, outputs and captured artifacts. **Redact every secret first**: write
`<REDACTED>` in its place. Build loops against env vars, so the credential stays in the environment
rather than in what you show. Captured artifacts carry auth headers: quote only the lines that carry
the signal. Never put production secrets or real `.env` values into a worker job.

## Phase 1: Build a feedback loop

**This is the skill.** If you have a **tight** pass/fail signal that goes red on _this_ bug, you will
find the cause; bisection, hypothesis-testing and instrumentation all just consume it. Without one,
no amount of reading code will save you. Spend disproportionate effort here.

### Ways to construct one, in roughly this order

1. **Failing test** at whatever seam reaches the bug: unit, integration, e2e.
2. **Curl / HTTP script** against a running dev server.
3. **CLI invocation** with a fixture input, diffing stdout against a known-good snapshot.
4. **Headless browser script** (Playwright / Puppeteer) that drives the UI and asserts on DOM, console or network.
5. **Replay a captured trace**: save a real request, payload or event log (redacted) and replay it through the code path in isolation.
6. **Throwaway harness**: the smallest subset of the system (one service, mocked external deps) that runs the bug path with one call.
7. **Property / fuzz loop**: for "sometimes wrong output", run 1000 random inputs and look for the failure mode.
8. **Bisection harness**: if the bug appeared between two known states (commit, dataset, version), automate "boot at X, check" and `git bisect run` it.
9. **Differential loop**: run the same input through old vs new version (or two configs) and diff outputs.
10. **Human-in-the-loop script**: last resort, only when a human must act (a device, a sign-in). Copy `scripts/hitl-loop.template.sh`; it needs the user's terminal, so ask the user to run it and paste the captured `KEY=VALUE` lines.

### Tighten the loop

- Faster: cache setup, skip unrelated init, narrow the test scope (TestScope for pytest while iterating).
- Sharper: assert on the specific symptom, not "didn't crash".
- Deterministic: pin time, seed RNG, isolate the filesystem, freeze network.

A 30-second flaky loop is barely better than none; a 2-second deterministic one is a superpower.

### Non-deterministic bugs

The goal is a **higher reproduction rate**, not a clean repro. Loop the trigger 100×, parallelise, add
stress, narrow timing windows. A 50% flake is debuggable; 1% is not, so raise the rate first.

### When you genuinely cannot build a loop

Do not hypothesise-and-patch. Finish every other part of the task, then record the blocker in Brokan:
what you tried, and what would unblock it: (a) access to the environment that reproduces it, (b) a
redacted artifact (HAR, log dump, core dump, timestamped screen recording), or (c) approval for
temporary production instrumentation. Report it as blocked, not fixed.

### Completion criterion: a tight loop that goes red

Phase 1 is done when you can name **one command** (script path, test invocation, curl) that you have
**already run** (show the invocation and redacted output) and that is:

- [ ] **Red-capable**: drives the real bug code path and asserts the **user's exact symptom**, so it goes red on this bug and green once fixed.
- [ ] **Deterministic**: same verdict every run (flaky bugs: a pinned, high reproduction rate).
- [ ] **Fast**: seconds, not minutes.
- [ ] **Agent-runnable**: runs unattended.

If you catch yourself reading code to build a theory before this command exists, **stop**: that is the
exact failure this skill prevents.

## Phase 2: Reproduce + minimise

Run the loop and watch it go red. Confirm:

- [ ] It is the failure the **user** described, not a nearby one. Wrong bug = wrong fix.
- [ ] It reproduces across runs (or at a high enough rate).
- [ ] You captured the exact symptom (message, wrong output, timing) to verify the fix against later.

Then **minimise**: cut inputs, callers, config, data and steps **one at a time**, re-running after each
cut, until every remaining element is load-bearing (removing any one turns the loop green). The minimal
repro shrinks the hypothesis space and becomes the regression test.

## Phase 3: Hypothesise

Write **3-5 ranked hypotheses** before testing any. One hypothesis anchors on the first plausible idea.
Each must be **falsifiable**:

> "If <X> is the cause, then <changing Y> will make the bug disappear / <changing Z> will make it worse."

No prediction means it is a vibe: sharpen or drop it. Post the ranked list as a Brokan note (the user
may re-rank it from domain knowledge) and continue with your ranking without waiting.

## Phase 4: Instrument

Every probe maps to one prediction from Phase 3. **Change one variable at a time**; never rewrite a
module to "see if it helps".

1. Debugger / REPL inspection when the environment supports it.
2. Targeted logs at the boundaries that distinguish hypotheses.
3. Never "log everything and grep".

**Tag every debug log** with a unique prefix such as `[DEBUG-a4f2]` so cleanup is one grep.

**Performance**: logs are usually wrong. Take a baseline measurement first (timing harness, profiler,
query plan), then bisect. Measure first, fix second, and compare on the same machine and inputs.

## Phase 5: Fix + regression test

Write the regression test **before the fix**, at a **correct seam**: one where the test exercises the
real bug pattern as it happens at the call site. If the only seam is too shallow (a single-caller test
for a multi-caller bug, a unit test that cannot replay the chain), a test there gives false confidence;
say so in the task: the architecture is preventing the bug from being locked down.

With a correct seam:

1. Turn the minimised repro into a failing test at that seam. Its expected value comes from the bug
   report or the spec, never recomputed the way the code computes it.
2. Run it and keep the RED output as evidence. If you forced red by mutating code or a fixture, `diff`
   against a pristine copy to prove the mutation landed.
3. Apply the smallest fix for the confirmed hypothesis.
4. Watch the test pass.
5. Re-run the Phase 1 loop against the original, un-minimised scenario.

## Phase 6: Cleanup

Required before saying "fixed":

- [ ] The original repro no longer reproduces (Phase 1 loop re-run, output shown).
- [ ] The regression test passes, or the missing seam is recorded in the task.
- [ ] Every `[DEBUG-...]` line is removed (grep the prefix).
- [ ] Throwaway harnesses are deleted or moved to a clearly marked debug location.
- [ ] The commit message names the hypothesis that turned out correct.
- [ ] If the user or a reviewer had to catch this, add one `CHECKS.md` line for it.

Then the normal MEGAI flow: full required suites, `diff-security`, `megai-change-review`, delivery.
The proof line for the bug is `PASS <symptom> — <repro command>: red before (<evidence>), green after (<evidence>)`.
