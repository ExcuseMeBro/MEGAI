# Verification details

Read before adding a `CHECKS.md` line and before running `megai-change-review`.

## Executable rules and CLI coverage

For a measurable requirement use the existing blocking project job: add a test, lint
rule or coverage threshold there and prove a violating fixture fails. Use the same
command locally. Do not enable disabled CI, change branch protection, or claim PR
rejection from a local check. Keep approval and judgment calls in instructions.

Pi and Claude Code on this Mac: `git hook list pre-push` includes `megai-ci`. It
checks the actual destination tip and pushed SHA for dev/main/master, including
`megai-deliver`. It protects existing root CHECKS.md bullets and requires 100% of
**instrumented added or modified lines** in CLI sources (`cli.*`, `cli/`, `bin/*`;
JS/TS, Python, Go, Rust, Dart, Ruby; tests and fixtures excluded). No whole-repo
coverage target. Each changed CLI file needs measured lines. Use repository-relative
paths. Do not fabricate reports, disable instrumentation, bypass hooks, or lower gates.

For CLI code commit the candidate on the task branch after focused checks. Run the
required test suite once under `megai-ci run origin/dev -- COMMAND ...` from the clean
worktree root before merging. The command must exit zero and produce fresh LCOV,
coverage.py JSON or a root Go module coverprofile at `$MEGAI_COVERAGE`. Examples:

```sh
megai-ci run origin/dev -- sh -ec 'coverage run -m pytest && coverage json -o "$MEGAI_COVERAGE"'
megai-ci run origin/dev -- sh -ec 'go test -coverprofile="$MEGAI_COVERAGE" ./...'
megai-ci run origin/dev -- sh -ec 'node --test --experimental-test-coverage --test-reporter=lcov --test-reporter-destination="$MEGAI_COVERAGE"'
```

These show the report format, not permission to bypass fleet or project gates. For a
heavy suite wrap the worker/slot invocation, fetch its fresh report and copy it there
on success. A new base or candidate invalidates the result. The hook never runs repo
scripts. A missing report, failed test or unknown range blocks delivery; fetch the
base or fix the instrumentation. For a new destination use the empty-tree ID printed
by the hook. The local proof is not a security boundary against the same user.

For server enforcement use a trusted copy of `~/.local/bin/megai-ci` (Python 3.9+
with Git) on the runner and run the same `run` command with the fetched PR merge-base
or pre-push SHA, not the local receipt. Use a required, non-optional job, no cached
reports or PR secrets. A project with equivalent native checks should keep them.

## CHECKS.md

When the user or a reviewer catches a mistake a check could have caught, add one line
`- <observable pass/fail check> (source: <task id>)`; keep the file under 40 lines. Never
edit or delete a line to make work pass; that needs the user's OK and a
`Checks-Change: <reason>` commit trailer.

## Independent checker

- Run `megai-change-review` once on the final candidate with `--fail-on critical` only
  for Factory, AGENTS.md risk areas or over ~400 changed non-test lines. Use the
  inherited model; no automatic fallback or second model.
- Verify each critical/high finding in code: if it holds, test first, then fix; if not,
  record one line of evidence.
- Only a confirmed critical or a FAIL check blocks delivery. Re-review at most once, and
  only after fixing a critical or a FAIL check; never rerun to chase a better verdict.
- A timeout, exit 2/4 or a malformed report is not a blocker and is not retried: write
  `review: unavailable (<reason>)` under NOT CHECKED and deliver on your own diff review.
